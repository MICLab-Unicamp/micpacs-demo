"""
================================================================
Listen on the orthanc-origin instance for changes to studies
and forward them to the orthanc-anon instance.
Also listen for incoming HTTP requests to sync labels.
================================================================
"""

import os
import json
import orthanc
from urllib.parse import unquote

# Configuration from environment variables
DBNAME = os.getenv("ORTHANC__POSTGRESQL__DATABASE")
DB_USERNAME = os.getenv("ORTHANC__POSTGRESQL__USERNAME")
DB_PASSWORD = os.getenv("ORTHANC__POSTGRESQL__PASSWORD")
VERBOSE_ENABLED = os.getenv("VERBOSE_ENABLED", "false").lower() == "true"

# Initialize logging first, before importing other modules
from logging_config import setup_orthanc_plugins_logging
setup_orthanc_plugins_logging(verbose=VERBOSE_ENABLED)

from auth_filter import AuthorizationFilter
from routing import upload_instance, insert_instance, anonymize_and_forward_instance, sync_deleted_resource
from micpacs_db import MICPACSDB

DB = None

RESOURCE_TYPES = {
    orthanc.ResourceType.PATIENT: "patient",    # 0
    orthanc.ResourceType.STUDY: "study",        # 1
    orthanc.ResourceType.SERIES: "series",      # 2
    orthanc.ResourceType.INSTANCE: "instance"   # 3
}

RESOURCE_LEVELS = {
    "patients": "patient",
    "studies": "study",
    "series": "series",
    "instances": "instance"
}


def build_db() -> MICPACSDB | None:
    if not all([DBNAME, DB_USERNAME, DB_PASSWORD]):
        raise RuntimeError("Database credentials are not configured for micpacs-db.")
    try:
        db = MICPACSDB(dbname=DBNAME, user=DB_USERNAME, password=DB_PASSWORD)
    except Exception as exc:
        orthanc.LogError(f"Failed to initialize micpacs-db: {exc}")
        return None
    if db.test_connection():
        orthanc.LogInfo("Successfully connected to micpacs-db")
        return db
    orthanc.LogError("Failed to connect to micpacs-db")
    return None


def ensure_db_ready(db: MICPACSDB) -> bool:
    if db is None:
        orthanc.LogError("micpacs-db is not initialized")
        return False
    if db.pool is None:
        orthanc.LogInfo("Initializing micpacs-db connection pool...")
        if not db.initialize_pool():
            orthanc.LogError("Failed to initialize micpacs-db connection pool")
            return False
    return True


def send_json_error(output, status: int, error: str, message: str) -> None:
    output.SendHttpStatus(
        status,
        json.dumps({"ok": False, "error": error, "message": message}).encode("utf-8"),
    )


def QueryResources(output, uri, **request):
    """
    Handle POST /micpacs/query for combined DICOM and study metadata queries.
    """
    if request.get("method") != "POST":
        output.SendMethodNotAllowed("POST")
        return

    try:
        payload = json.loads(request.get("body", b"{}"))
    except Exception:
        send_json_error(output, 400, "INVALID_JSON", "Request body must be valid JSON")
        return
    if not isinstance(payload, dict):
        send_json_error(output, 400, "INVALID_PAYLOAD", "Request body must be a JSON object")
        return

    resource_levels = {
        "patients": "patient",
        "studies": "study",
        "series": "series",
        "instances": "instance",
    }
    resource_type = payload.get("Level")
    dicom_query = payload.get("Query", {})
    metadata_query = payload.get("StudyMetadata")
    if resource_type not in resource_levels:
        send_json_error(output, 400, "INVALID_RESOURCE_TYPE", "Level must be patients, studies, series, or instances")
        return
    if not isinstance(dicom_query, dict):
        send_json_error(output, 400, "INVALID_DICOM_QUERY", "Query must be a DICOM tag object")
        return
    if not isinstance(metadata_query, dict):
        send_json_error(output, 400, "INVALID_METADATA_QUERY", "StudyMetadata must be an object")
        return
    if set(metadata_query) - {"data_origin", "attributes"}:
        send_json_error(output, 400, "INVALID_METADATA_QUERY", "StudyMetadata supports data_origin and attributes only")
        return

    data_origin = metadata_query.get("data_origin")
    attributes = metadata_query.get("attributes")
    if data_origin is not None and not isinstance(data_origin, str):
        send_json_error(output, 400, "INVALID_DATA_ORIGIN", "data_origin must be a string")
        return
    if attributes is not None and not isinstance(attributes, dict):
        send_json_error(output, 400, "INVALID_ATTRIBUTES", "attributes must be a JSON object")
        return
    if data_origin is None and not attributes:
        send_json_error(output, 400, "EMPTY_METADATA_QUERY", "At least one study metadata filter is required")
        return

    labels = payload.get("Labels")
    labels_constraint = payload.get("LabelsConstraint", "All")
    requested_tags = payload.get("RequestedTags")
    expand = payload.get("Expand", False)
    if labels is not None and (not isinstance(labels, list) or not all(isinstance(label, str) for label in labels)):
        send_json_error(output, 400, "INVALID_LABELS", "Labels must be a list of strings")
        return
    if labels_constraint not in {"All", "Any", "None"}:
        send_json_error(output, 400, "INVALID_LABELS_CONSTRAINT", "LabelsConstraint must be All, Any, or None")
        return
    if not isinstance(expand, bool):
        send_json_error(output, 400, "INVALID_EXPAND", "Expand must be a boolean")
        return
    if requested_tags is not None and (not isinstance(requested_tags, list) or not all(isinstance(tag, str) for tag in requested_tags)):
        send_json_error(output, 400, "INVALID_REQUESTED_TAGS", "RequestedTags must be a list of strings")
        return

    if not ensure_db_ready(DB):
        send_json_error(output, 503, "DB_NOT_READY", "Database is not ready")
        return

    find_payload = {"Level": resource_type, "Query": dicom_query}
    if labels:
        find_payload["Labels"] = labels
        find_payload["LabelsConstraint"] = labels_constraint
    if expand or requested_tags:
        find_payload["Expand"] = True
    if requested_tags:
        find_payload["RequestedTags"] = requested_tags

    try:
        found = json.loads(orthanc.RestApiPost("/tools/find", json.dumps(find_payload).encode("utf-8")))
        if not isinstance(found, list):
            raise RuntimeError("Orthanc returned an invalid find response")
        resource_ids = []
        for resource in found:
            resource_id = resource.get("ID") if isinstance(resource, dict) else resource
            if not isinstance(resource_id, str):
                raise RuntimeError("Orthanc find result did not contain a resource ID")
            resource_ids.append(resource_id)

        matching_ids = DB.filter_orthanc_ids_by_study_metadata(
            resource_level=resource_levels[resource_type],
            orthanc_ids=resource_ids,
            data_origin=data_origin,
            attributes=attributes,
            pacs_instance="origin",
        )
        filtered = [
            resource
            for resource, resource_id in zip(found, resource_ids)
            if resource_id in matching_ids
        ]
        output.AnswerBuffer(json.dumps(filtered), "application/json")
    except Exception as exc:
        orthanc.LogError(f"Failed to execute metadata query: {exc}")
        send_json_error(output, 500, "QUERY_FAILED", "Failed to execute query against Orthanc and micpacs-db")


def UploadInstance(output, uri, **request):
    """
    Handle POST /micpacs/instances/upload.

    Expected request:
    - Header `upload-path` (string): original file path to persist in micpacs-db.
    - Body: raw DICOM bytes.

    Responses:
    - Success: JSON body with `ok=true` and the orthanc IDs of the uploaded instance.
    - Error: JSON body with `ok=false`, `error`, and `message`.
        - 400 for invalid payload
        - 503 if micpacs-db is not ready
        - 500 if failed to upload to Orthanc or insert into micpacs-db
        - 404 if the instance was not found in micpacs-db after upload
    """
    # Only allow POST requests to this route
    if request.get("method") != "POST":
        output.SendMethodNotAllowed("POST")
        return

    headers = request.get("headers")
    if not headers or not isinstance(headers, dict):
        send_json_error(output, 400, "INVALID_HEADERS", "Headers are required and must be a dictionary")
        return

    upload_path = headers.get("upload-path")
    if not upload_path or not isinstance(upload_path, str):
        send_json_error(output, 400, "INVALID_UPLOAD_PATH", "upload_path is required and must be a string")
        return
    upload_path = unquote(upload_path)

    body = request.get("body", b"")
    if not body:
        # Invalid payload - body is empty
        send_json_error(output, 400, "INVALID_DICOM", "Request body must contain a DICOM file")
        return

    if not ensure_db_ready(DB):
        orthanc.LogWarning("Skipping REST new instance handling: micpacs-db is not ready.")
        # DB is not ready
        send_json_error(output, 503, "DB_NOT_READY", "Database is not ready")
        return

    uploaded_instance = upload_instance(body)
    if not uploaded_instance:
        orthanc.LogError(f"Failed to upload instance through origin plugin route for {uri}")
        send_json_error(output, 500, "UPLOAD_FAILED", "Failed to upload DICOM through origin plugin route")
        return

    instance_id = uploaded_instance.get("ID")
    if not instance_id or not isinstance(instance_id, str):
        send_json_error(output, 500, "MISSING_INSTANCE_ID", "Orthanc response did not include an instance ID")
        return

    inserted = insert_instance(instance_id, DB)
    if not inserted:
        send_json_error(output, 500, "INSERT_FAILED", "Failed to insert instance into micpacs-db")
        return

    updated = DB.update_instance_upload_path(instance_id, upload_path)
    if updated is None:
        send_json_error(output, 404, "INSTANCE_NOT_FOUND", "Instance was not found in micpacs-db")
        return
    if updated is False:
        send_json_error(output, 500, "UPLOAD_PATH_UPDATE_FAILED", "Failed to update upload_path in micpacs-db")
        return

    # Successfully inserted the new instance into micpacs-db
    response = {"ok": True, **uploaded_instance}
    output.AnswerBuffer(json.dumps(response), "application/json")


def AnonymizeAndForward(output, uri, **request):
    """
    Handle PUT /micpacs/instances/{instance_id}/anonymize-and-forward.

    Expected request:
    - Header `force` (optional string, "true" or "false", default "false"): whether to force forwarding even if the instance was already forwarded before.
    - Path group 0: Orthanc `instance_id`.

    Responses:
    - Success: `{"ok": true, "instance_id": ...}`.
    - Error: JSON body with `ok=false`, `error`, and `message`.
        - 400 for invalid instance_id
        - 503 if micpacs-db is not ready
        - 500 if failed to anonymize and forward to orthanc-anon
    """
    # Only allow PUT requests to this route
    if request.get("method") != "PUT":
        output.SendMethodNotAllowed("PUT")
        return

    groups = request.get("groups")
    if not groups or not isinstance(groups, (list, tuple)):
        send_json_error(output, 400, "INVALID_PATH_GROUPS", "Path groups are required and must be a list or tuple")
        return

    instance_id = groups[0]
    if not instance_id:
        send_json_error(output, 400, "INVALID_INSTANCE_ID", "instance_id is required in the URI")
        return

    headers = request.get("headers")
    if headers and isinstance(headers, dict):
        force = headers.get("force", "false").lower() == "true"
        orthanc.LogInfo(f"Received request to anonymize and forward instance {instance_id} with force={force}")
    else:
        force = False

    if not ensure_db_ready(DB):
        orthanc.LogWarning(f"Skipping REST forwarding: micpacs-db is not ready. Orthanc Instance ID: {instance_id}")
        send_json_error(output, 503, "DB_NOT_READY", "Database is not ready")
        return

    instance_exists = DB.check_resource_is_mapped("instance", instance_id)
    if not instance_exists:
        inserted = insert_instance(instance_id, DB)
        if not inserted:
            orthanc.LogError(f"Instance {instance_id} was not found in micpacs-db and failed to be inserted.")
            send_json_error(output, 500, "INSERT_FAILED", "Failed to insert instance into micpacs-db")
            return
        orthanc.LogInfo(f"Instance {instance_id} was not found in micpacs-db. It has been inserted but it may be missing metadata.")

    forwarded = anonymize_and_forward_instance(instance_id, DB, force)
    if not forwarded:
        send_json_error(output, 500, "FORWARD_FAILED", "Failed to forward instance to orthanc-anon")
        return

    # Successfully anonymized and forwarded the instance to orthanc-anon
    output.AnswerBuffer(
        json.dumps({"ok": True, "instance_id": instance_id}),
        "application/json",
    )


def UpdateStudyMetadata(output, uri, **request):
    """
    Handle PUT /micpacs/studies/{study_id}/update-metadata.

    Expected request:
    - Path group 0: Orthanc `study_id`.
    - JSON body:
      - `data_origin` (optional string)
      - `attributes` (optional object)

    Responses:
    - Success: `{"ok": true, "study_id": ...}`.
    - Error: JSON body with `ok=false`, `error`, and `message`.
        - 400 for invalid payload
        - 503 if micpacs-db is not ready
        - 500 if failed to update micpacs-db
    """
    # Only allow PUT requests to this route
    if request.get("method") != "PUT":
        output.SendMethodNotAllowed("PUT")
        return

    groups = request.get("groups")
    if not groups or not isinstance(groups, (list, tuple)):
        send_json_error(output, 400, "INVALID_PATH_GROUPS", "Path groups are required and must be a list or tuple")
        return

    study_id = groups[0]
    if not study_id:
        send_json_error(output, 400, "INVALID_STUDY_ID", "study_id is required in the URI")
        return

    try:
        payload = json.loads(request.get("body", b"{}"))
    except Exception as exc:
        orthanc.LogError(f"Invalid JSON body for {uri}: {exc}")
        send_json_error(output, 400, "INVALID_JSON", "Request body must be valid JSON")
        return
    if not isinstance(payload, dict):
        send_json_error(output, 400, "INVALID_PAYLOAD", "Request body must be a JSON object")
        return

    data_origin = payload.get("data_origin")
    attributes = payload.get("attributes")
    if data_origin is not None and not isinstance(data_origin, str):
        send_json_error(output, 400, "INVALID_DATA_ORIGIN", "data_origin must be a string when provided")
        return
    if attributes is not None and not isinstance(attributes, dict):
        send_json_error(output, 400, "INVALID_ATTRIBUTES", "attributes must be a JSON object when provided")
        return

    if not ensure_db_ready(DB):
        orthanc.LogWarning(f"Skipping REST study metadata update: micpacs-db is not ready. Orthanc Study ID: {study_id}")
        send_json_error(output, 503, "DB_NOT_READY", "Database is not ready")
        return

    updated = DB.update_study_metadata(ID=study_id, data_origin=data_origin, attributes=attributes)
    if not updated:
        send_json_error(output, 500, "STUDY_METADATA_UPDATE_FAILED", "Failed to update study metadata in micpacs-db")
        return

    # Successfully updated study metadata in micpacs-db
    output.AnswerBuffer(
        json.dumps({"ok": True, "study_id": study_id}),
        "application/json",
    )


def GetParentsIds(output, uri, **request):
    """
    Get the parent IDs from a resource (e.g. study and patient IDs for a series).
    endpoint: GET /micpacs/{resource_type}/{resource_id}/parents-ids
    Expected request:
    - Path group 0: Orthanc `resource_type` (patients, studies, series, or instances).
    - Path group 1: Orthanc `resource_id`.

    Responses:
    - Success: JSON body with parent IDs.
    - Error: JSON body with `ok=false`, `error`, and `message`.
        - 400 for invalid path groups
        - 503 if micpacs-db is not ready
        - 500 if failed to retrieve parent IDs from Orthanc
    """
    # Only allow GET requests to this route
    if request.get("method") != "GET":
        output.SendMethodNotAllowed("GET")
        return

    groups = request.get("groups")
    if not groups or not isinstance(groups, (list, tuple)) or len(groups) < 2:
        send_json_error(output, 400, "INVALID_PATH_GROUPS", "Path groups are required and must be a list or tuple with at least 2 elements")
        return

    resource_type = groups[0]
    resource_id = groups[1]
    if resource_type not in ["patients", "studies", "series", "instances"]:
        send_json_error(output, 400, "INVALID_RESOURCE_TYPE", "resource_type must be one of 'patients', 'studies', 'series', or 'instances'")
        return
    if not resource_id:
        send_json_error(output, 400, "INVALID_RESOURCE_ID", "resource_id is required in the URI")
        return

    if not ensure_db_ready(DB):
        orthanc.LogWarning(f"Skipping REST get parents IDs: micpacs-db is not ready. Resource type={resource_type}, ID={resource_id}")
        send_json_error(output, 503, "DB_NOT_READY", "Database is not ready")
        return

    try:
        parents_ids = DB.get_parents_ids(resource_level=RESOURCE_LEVELS.get(resource_type), orthanc_id=resource_id, pacs_instance="origin")
        output.AnswerBuffer(json.dumps(parents_ids), "application/json")
    except Exception as exc:
        orthanc.LogError(f"Failed to retrieve parents IDs for {RESOURCE_LEVELS.get(resource_type)} {resource_id}: {exc}")
        send_json_error(output, 500, "FAILED_TO_RETRIEVE_PARENTS_IDS", f"Failed to retrieve parents IDs: {exc}")


def GetAnonymizedIds(output, uri, **request):
    """
    Get the anonymized IDs corresponding to the original resource and its parents.
    endpoint: GET /micpacs/{resource_type}/{resource_id}/anonymized-ids
    Expected request:
    - Path group 0: Orthanc `resource_type` (patients, studies, series, or instances).
    - Path group 1: Orthanc `resource_id`.

    Responses:
    - Success: JSON body with `ok=true` and the anonymized IDs.
    - Error: JSON body with `ok=false`, `error`, and `message`.
        - 400 for invalid instance_id
        - 503 if micpacs-db is not ready
        - 500 if failed to retrieve anonymized IDs from Orthanc
    """
    # Only allow GET requests to this route
    if request.get("method") != "GET":
        output.SendMethodNotAllowed("GET")
        return

    groups = request.get("groups")
    if not groups or not isinstance(groups, (list, tuple)) or len(groups) < 2:
        send_json_error(output, 400, "INVALID_PATH_GROUPS", "Path groups are required and must be a list or tuple with at least 2 elements")
        return

    resource_type = groups[0]
    resource_id = groups[1]
    if resource_type not in ["patients", "studies", "series", "instances"]:
        send_json_error(output, 400, "INVALID_RESOURCE_TYPE", "resource_type must be one of 'patients', 'studies', 'series', or 'instances'")
        return
    if not resource_id:
        send_json_error(output, 400, "INVALID_RESOURCE_ID", "resource_id is required in the URI")
        return

    if not ensure_db_ready(DB):
        orthanc.LogWarning(f"Skipping REST get anonymized IDs: micpacs-db is not ready. Resource type: {resource_type}, Resource ID: {resource_id}")
        send_json_error(output, 503, "DB_NOT_READY", "Database is not ready")
        return

    try:
        parents_ids = DB.get_parents_ids(resource_level=RESOURCE_LEVELS.get(resource_type), orthanc_id=resource_id, pacs_instance="origin")
        anonymized_ids = {}
        for key in parents_ids:
            resource_level = key[:-3]  # e.g. "patient_id" -> "patient"
            anonymized_id = DB.get_anonymized_orthanc_id(resource_level=resource_level, original_orthanc_id=parents_ids[key])
            anonymized_ids[key] = anonymized_id
        output.AnswerBuffer(json.dumps(anonymized_ids), "application/json")
    except Exception as exc:
        orthanc.LogError(f"Failed to retrieve anonymized IDs for {RESOURCE_LEVELS.get(resource_type)} {resource_id}: {exc}")
        send_json_error(output, 500, "FAILED_TO_RETRIEVE_ANONYMIZED_IDS", f"Failed to retrieve anonymized IDs: {exc}")


class OnChangeCallback:
    def __call__(self, change_type, level, resource_id):
        if change_type == orthanc.ChangeType.ORTHANC_STARTED:
            global DB
            DB = build_db()

        if change_type == orthanc.ChangeType.ORTHANC_STOPPED:
            DB.close_pool()

        if change_type == orthanc.ChangeType.DELETED:
            resource_type = RESOURCE_TYPES.get(level)
            if not ensure_db_ready(DB):
                orthanc.LogWarning(f"Skipping DELETED handling: micpacs-db is not ready. Resource type={resource_type}, ID={resource_id}")
                return
            sync_deleted_resource(resource_type, resource_id, DB)
            return


orthanc.RegisterIncomingHttpRequestFilter(AuthorizationFilter)
orthanc.RegisterRestCallback("/micpacs/query", QueryResources)
orthanc.RegisterRestCallback("/micpacs/instances/upload", UploadInstance)
orthanc.RegisterRestCallback("/micpacs/instances/(.*)/anonymize-and-forward", AnonymizeAndForward)
orthanc.RegisterRestCallback("/micpacs/studies/(.*)/update-metadata", UpdateStudyMetadata)
orthanc.RegisterRestCallback("/micpacs/(patients|studies|series|instances)/(.*)/parents-ids", GetParentsIds)
orthanc.RegisterRestCallback("/micpacs/(patients|studies|series|instances)/(.*)/anonymized-ids", GetAnonymizedIds)
orthanc.RegisterOnChangeCallback(OnChangeCallback())
orthanc.LogInfo("MICPACS Origin Listener loaded")