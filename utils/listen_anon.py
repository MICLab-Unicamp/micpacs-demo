"""
================================================================
Listen on the orthanc-anon instance for incoming
HTTP requests and apply authorization rules.
Also expose endpoints for retrieving original metadata.
================================================================
"""

import os
import json
import orthanc

# Configuration from environment variables
DBNAME = os.getenv("ORTHANC__POSTGRESQL__DATABASE")
DB_USERNAME = os.getenv("ORTHANC__POSTGRESQL__USERNAME")
DB_PASSWORD = os.getenv("ORTHANC__POSTGRESQL__PASSWORD")
VERBOSE_ENABLED = os.getenv("VERBOSE_ENABLED", "false").lower() == "true"

TARGET_URL = "http://orthanc-origin:8042"
ORTHANC_ADMIN_USERNAME = os.getenv("ORTHANC_ADMIN_USERNAME")
ORTHANC_ADMIN_PASSWORD = os.getenv("ORTHANC_ADMIN_PASSWORD")

# Initialize logging first, before importing other modules
from logging_config import setup_orthanc_plugins_logging
setup_orthanc_plugins_logging(verbose=VERBOSE_ENABLED)

from auth_filter import AuthorizationFilter
from orthanc_api import http_get
from micpacs_db import MICPACSDB

DB = None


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
            pacs_instance="anon",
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


def GetOriginalInstanceTags(output, uri, **request):
    """
    Handle GET /micpacs/instances/{anonymized_instance_id}/original-tags.

    Resolves an anonymized instance ID to the original instance and returns its DICOM tags.
    This is useful when downloading from orthanc-anon but needing the original metadata.

    Expected request:
    - Path group 0: Anonymized Orthanc `instance_id` (from orthanc-anon).

    Responses:
    - Success: JSON body with original DICOM tags.
    - Error: JSON body with `ok=false`, `error`, and `message`.
        - 400 for invalid instance_id
        - 503 if micpacs-db is not ready
        - 404 if the mapping was not found in micpacs-db
        - 500 if failed to retrieve tags from orthanc-origin
    """
    # Only allow GET requests to this route
    if request.get("method") != "GET":
        output.SendMethodNotAllowed("GET")
        return

    groups = request.get("groups")
    if not groups or not isinstance(groups, (list, tuple)):
        send_json_error(output, 400, "INVALID_PATH_GROUPS", "Path groups are required and must be a list or tuple")
        return

    anonymized_instance_id = groups[0]
    if not anonymized_instance_id:
        send_json_error(output, 400, "INVALID_INSTANCE_ID", "instance_id is required in the URI")
        return

    if not ensure_db_ready(DB):
        orthanc.LogWarning(f"Skipping REST get original tags: micpacs-db is not ready. Anonymized Instance ID: {anonymized_instance_id}")
        send_json_error(output, 503, "DB_NOT_READY", "Database is not ready")
        return

    # Resolve anonymized ID to original ID
    original_instance_id = DB.get_original_orthanc_id("instance", anonymized_instance_id)
    if not original_instance_id:
        send_json_error(output, 404, "INSTANCE_MAPPING_NOT_FOUND", f"No mapping found for anonymized instance ID: {anonymized_instance_id}")
        return

    # Fetch the original instance tags from orthanc-origin
    try:
        tags = http_get(
            orthanc_url=TARGET_URL,
            endpoint=f"/instances/{original_instance_id}/simplified-tags",
            username=ORTHANC_ADMIN_USERNAME,
            password=ORTHANC_ADMIN_PASSWORD,
            decode_response=True
        )
        output.AnswerBuffer(json.dumps(tags), "application/json")
    except Exception as exc:
        orthanc.LogError(f"Failed to retrieve original instance tags for {original_instance_id}: {exc}")
        send_json_error(output, 500, "FAILED_TO_RETRIEVE_TAGS", f"Failed to retrieve original tags: {exc}")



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
        parents_ids = DB.get_parents_ids(resource_level=resource_type, orthanc_id=resource_id, pacs_instance="origin")
        output.AnswerBuffer(json.dumps(parents_ids), "application/json")
    except Exception as exc:
        orthanc.LogError(f"Failed to retrieve parents IDs for {resource_type} {resource_id}: {exc}")
        send_json_error(output, 500, "FAILED_TO_RETRIEVE_PARENTS_IDS", f"Failed to retrieve parents IDs: {exc}")


def GetOriginalIds(output, uri, **request):
    """
    Get the original IDs corresponding to the anonymized resource and its parents.
    endpoint: GET /micpacs/{resource_type}/{resource_id}/original-ids
    Expected request:
    - Path group 0: Orthanc `resource_type` (patients, studies, series, or instances).
    - Path group 1: Orthanc `resource_id`.

    Responses:
    - Success: JSON body with original IDs.
    - Error: JSON body with `ok=false`, `error`, and `message`.
        - 400 for invalid path groups
        - 503 if micpacs-db is not ready
        - 500 if failed to retrieve original IDs from micpacs-db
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
        orthanc.LogWarning(f"Skipping REST get original IDs: micpacs-db is not ready. Resource type={resource_type}, ID={resource_id}")
        send_json_error(output, 503, "DB_NOT_READY", "Database is not ready")
        return

    try:
        parents_ids = DB.get_parents_ids(resource_level=resource_type, orthanc_id=resource_id, pacs_instance="origin")
        original_ids = {}
        for key in parents_ids:
            resource_level = key[:-3]  # e.g. "patient_id" -> "patient"
            original_id = DB.get_original_orthanc_id(resource_level=resource_level, anonymized_orthanc_id=parents_ids[key])
            original_ids[key] = original_id
        output.AnswerBuffer(json.dumps(original_ids), "application/json")
    except Exception as exc:
        orthanc.LogError(f"Failed to retrieve original ID for {resource_type} {resource_id}: {exc}")
        send_json_error(output, 500, "FAILED_TO_RETRIEVE_ORIGINAL_ID", f"Failed to retrieve original ID: {exc}")


class OnChangeCallback:
    def __call__(self, change_type, level, resource_id):
        if change_type == orthanc.ChangeType.ORTHANC_STARTED:
            global DB
            DB = build_db()

        if change_type == orthanc.ChangeType.ORTHANC_STOPPED:
            if DB is not None:
                DB.close_pool()


orthanc.RegisterIncomingHttpRequestFilter(AuthorizationFilter)
orthanc.RegisterRestCallback("/micpacs/query", QueryResources)
orthanc.RegisterRestCallback("/micpacs/instances/(.*)/original-tags", GetOriginalInstanceTags)
orthanc.RegisterRestCallback("/micpacs/(patients|studies|series|instances)/(.*)/parents-ids", GetParentsIds)
orthanc.RegisterRestCallback("/micpacs/(patients|studies|series|instances)/(.*)/original-ids", GetOriginalIds)
orthanc.RegisterOnChangeCallback(OnChangeCallback())
orthanc.LogInfo("MICPACS Anon Listener loaded")