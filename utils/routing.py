"""
================================================================
MICPACS Routing Utilities

Functions to retrieve, anonymize, and forward studies from
the Origin Orthanc instance to the Anon Orthanc instance.
================================================================
"""
import os
import orthanc
from anonymization import anonymize_tags
from orthanc_api import api_get, api_post, api_put, http_get, http_post, http_delete
from micpacs_db import MICPACSDB

# orthanc-origin: Origin PACS -> Receives original studies, forwards to Anon
# orthanc-anon: Anonymized PACS -> Receives anonymized studies from Origin

TARGET_MODALITY = "MICPACS_ANON"
TARGET_URL = "http://orthanc-anon:8043"
ORTHANC_ADMIN_USERNAME = os.getenv("ORTHANC_ADMIN_USERNAME")
ORTHANC_ADMIN_PASSWORD = os.getenv("ORTHANC_ADMIN_PASSWORD")

RESOURCE_TYPE_TO_ENDPOINT = {
    "patient": "/patients",
    "study": "/studies",
    "series": "/series",
    "instance": "/instances"
}

def get_origin_orthanc_ids(instance_id: str) -> dict | None:
    """
    Retrieves the original Orthanc IDs (patient, study, series, instance) for a given instance ID from Origin PACS.
    """
    try:
        response_series = api_get(f"/instances/{instance_id}/series", decode_response=True)
        series_id = response_series.get("ID")
        response_study = api_get(f"/instances/{instance_id}/study", decode_response=True)
        study_id = response_study.get("ID")
        patient_id = response_study.get("ParentPatient")
        return {
            "instance_id": instance_id,
            "series_id": series_id,
            "study_id": study_id,
            "patient_id": patient_id,
        }
    except Exception as exc:
        orthanc.LogError(f"Failed to retrieve original Orthanc IDs for instance {instance_id} from Origin PACS: {exc}")
        return None


def get_origin_instance_tags(instance_id: str) -> dict | None:
    """
    Retrieves simplified DICOM tags for one instance from Origin PACS.
    """
    try:
        tags = api_get(
            f"/instances/{instance_id}/simplified-tags",
            decode_response=True
        )
    except Exception as exc:
        orthanc.LogError(f"Failed to retrieve original DICOM tags for instance {instance_id} from Origin PACS: {exc}")
        return None
    if isinstance(tags, dict):
        return tags
    return None


def get_anon_instance_tags(instance_id: str) -> dict | None:
    """
    Retrieves simplified DICOM tags for one instance from Anon PACS.
    """
    try:
        tags = http_get(
            orthanc_url=TARGET_URL,
            endpoint=f"/instances/{instance_id}/simplified-tags",
            username=ORTHANC_ADMIN_USERNAME,
            password=ORTHANC_ADMIN_PASSWORD,
            decode_response=True
        )
    except Exception as exc:
        orthanc.LogError(f"Failed to retrieve simplified DICOM tags for instance {instance_id} from Anon PACS: {exc}")
        return None
    if isinstance(tags, dict):
        return tags
    return None


def get_instance_upload_path(instance_id: str) -> str | None:
    """
    Reads UploadPath metadata from one Origin instance.
    Returns None if UploadPath is not present.
    """
    try:
        value = api_get(f"/instances/{instance_id}/metadata/UploadPath", decode_response=True)
    except Exception as exc:
        message = str(exc).lower()
        if "404" in message or "unknown resource" in message:
            return None
        orthanc.LogError(f"Failed to read UploadPath metadata for instance {instance_id}: {exc}")
        return None

    if isinstance(value, str) and value:
        return value
    return None


def was_forwarded(id: str) -> bool:
    """
    Checks if an instance has already been forwarded to Anon by looking for a specific metadata tag.
    """
    try:
        api_get(f"/instances/{id}/metadata/ForwardedAnonymized")
        return True
    except Exception as exc:
        message = str(exc).lower()
        if "404" in message or "unknown resource" in message:    # Instance has not been forwarded yet, metadata tag not found
            orthanc.LogInfo(f"Instance {id} has not been forwarded yet (no ForwardedAnonymized metadata tag found).")
            return False
        orthanc.LogError(f"Failed to check ForwardedAnonymized metadata for instance {id}: {exc}")
        return False


def mark_forwarded(id: str) -> bool:
    """
    Marks an instance as forwarded by setting a specific metadata tag.
    """
    try:
        api_put(f"/instances/{id}/metadata/ForwardedAnonymized", "true")
        return True
    except Exception as exc:
        orthanc.LogError(f"Failed to mark instance {id} as forwarded: {exc}")
        return False


def upload_instance(data: bytes) -> dict | None:
    """
    Uploads an instance to PACS via HTTP API.
    Args:
        data (bytes): The DICOM data to upload.
    Returns:
        dict | None: The response from PACS if upload was successful, None otherwise.
    """
    try:
        response = api_post(f"/instances", data=data, decode_response=True)
    except Exception as exc:
        orthanc.LogError(f"Failed to upload instance to PACS: {exc}")
        return None
    if isinstance(response, dict):
        return response
    orthanc.LogError(f"Unexpected response format when uploading instance to PACS: {response}")
    return None


def insert_instance(instance_id: str, db: MICPACSDB) -> bool:
    """
    Inserts a new instance into micpacs-db with its original Orthanc and DICOM IDs.
    """
    # Get original Orthanc IDs
    original_orthanc_ids = get_origin_orthanc_ids(instance_id)

    # Get original DICOM tags
    original_dicom_ids = get_origin_instance_tags(instance_id)

    # Add the new instance to the micpacs db
    inserted = db.insert_new_instance(
        original_orthanc_ids=original_orthanc_ids,
        original_dicom_ids=original_dicom_ids,
    )
    return inserted


def anonymize_and_forward_instance(instance_id: str, db: MICPACSDB, force: bool) -> bool:
    """
    Forwards an instance by its ID from Origin PACS to Anon PACS.
    """
    if not force and was_forwarded(instance_id):
        orthanc.LogInfo(f"Instance {instance_id} has already been forwarded. Skipping.")
        return True

    # Get original DICOM tags
    original_dicom_ids = get_origin_instance_tags(instance_id)

    # Anonymize the instance
    try:
        # Anonymize the DICOM tags to create the payload for the anonymization API
        anonymized_tags = anonymize_tags(original_dicom_ids, instance_id)
        if anonymized_tags is None:
            orthanc.LogError(f"No anonymized tags generated for instance {instance_id}")
            return False
        payload = {
            "Replace": anonymized_tags,
            "Force": True,
        }
        # Call the anonymization API route to get the anonymized DICOM
        anonymized_data = api_post(f"/instances/{instance_id}/anonymize", payload)
        if anonymized_data is None or not isinstance(anonymized_data, bytes):
            orthanc.LogError(f"Anonymization API did not return valid DICOM data for instance {instance_id}")
            return False
    except Exception as exc:
        orthanc.LogError(f"Anonymization failed for instance {instance_id}: {exc}")
        return False

    # Upload the anonymized instance directly to Anon PACS via HTTP API
    response = http_post(
        orthanc_url=TARGET_URL,
        endpoint="/instances",
        username=ORTHANC_ADMIN_USERNAME,
        password=ORTHANC_ADMIN_PASSWORD,
        data=anonymized_data,
        decode_response=True
    )
    if not isinstance(response, dict):
        orthanc.LogError(f"Failed to anonymize and forward instance {instance_id} to Anon PACS")
        return False

    # Get anonymized Orthanc IDs and DICOM tags
    anonymized_orthanc_ids = {
        "patient_id": response.get("ParentPatient"),
        "study_id": response.get("ParentStudy"),
        "series_id": response.get("ParentSeries"),
        "instance_id": response.get("ID"),
    }
    anonymized_instance_id = anonymized_orthanc_ids["instance_id"]
    if not anonymized_instance_id:
        orthanc.LogError(f"Missing anonymized Orthanc instance ID in upload response for original instance {instance_id}")
        return False

    anonymized_dicom_ids = get_anon_instance_tags(anonymized_instance_id)
    if anonymized_dicom_ids is None:
        orthanc.LogError(f"Failed to retrieve anonymized DICOM tags for instance {anonymized_instance_id}")
        return False

    # Add mapping to the micpacs db
    mapped = db.map_anonymized_data(
        original_orthanc_instance_id=instance_id,
        anonymized_orthanc_ids=anonymized_orthanc_ids,
        anonymized_dicom_ids=anonymized_dicom_ids,
    )
    if not mapped:
        orthanc.LogError(f"Failed to add mapping to micpacs-db for instance {instance_id} (anonymized instance ID: {anonymized_instance_id})")
        return False

    # Mark the original instance as forwarded
    if not mark_forwarded(instance_id):
        return False
    return True


def sync_instance_upload_path(instance_id: str, db: MICPACSDB) -> bool:
    """
    Syncs UploadPath metadata from Origin to instance.upload_paths.
    """
    upload_path = get_instance_upload_path(instance_id)
    if upload_path is None:
        orthanc.LogInfo(f"No UploadPath metadata found for instance {instance_id}, skipping upload path sync.")
        return True

    updated = db.update_instance_upload_path(instance_id, upload_path)
    if not updated:
        orthanc.LogError(f"Failed to update upload path for instance {instance_id} in micpacs-db.")
        return False
    orthanc.LogInfo(f"Updated upload path for instance {instance_id} in micpacs-db: {upload_path}")
    return True


def sync_deleted_resource(resource_type: str, resource_id: str, db: MICPACSDB) -> bool:
    """
    Mirrors deletions from Origin to Anon and removes matching mappings from micpacs-db.
    """
    # Delete the resource from micpacs-db
    _, original_id, anonymized_id = db.delete_resource(resource_type, resource_id)
    if original_id is not None and anonymized_id is None:
        orthanc.LogInfo(f"Deleted {resource_type} mapping for Origin ID {resource_id} from micpacs-db. No corresponding anonymized ID found, probably not forwarded to Anon PACS.")
        return True
    if original_id is None and anonymized_id is None:
        orthanc.LogError(f"Failed to delete {resource_type} mapping for Origin ID {resource_id} from micpacs-db")
        return False
    else:
        orthanc.LogInfo(f"Deleted {resource_type} mapping for Origin ID {resource_id} from micpacs-db. Corresponding anonymized ID was {anonymized_id}")

    try:
        endpoint_base = RESOURCE_TYPE_TO_ENDPOINT.get(resource_type)
        http_delete(
            orthanc_url=TARGET_URL,
            endpoint=f"{endpoint_base}/{anonymized_id}",
            username=ORTHANC_ADMIN_USERNAME,
            password=ORTHANC_ADMIN_PASSWORD,
        )
        orthanc.LogInfo(f"Deleted anonymized {resource_type} {anonymized_id} from Anon PACS (source Origin ID: {resource_id})")
    except Exception as exc:
        message = str(exc).lower()
        if "404" in message or "unknown resource" in message:
            orthanc.LogWarning(f"Anonymized {resource_type} {anonymized_id} not found in Anon PACS, it was probably already deleted (source Origin ID: {resource_id}): {exc}")
        else:
            orthanc.LogError(f"Failed to delete anonymized {resource_type} {anonymized_id} from Anon PACS (source Origin ID: {resource_id}): {exc}")
            return False
    return True