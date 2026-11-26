"""
================================================================
MICPACS Anonymization Utilities

Includes functions to generate consistent anonymized
identifiers, calculate patient age, and build anonymization
payloads based on DICOM tags.
================================================================
"""

import os
import uuid
import hashlib

import logging
logger = logging.getLogger(__name__)

# NOTE: Is it worth keeping some of the following tags?
# They are not directly identifiable, but may be useful for research purposes.
# However, as we are keepigng the original dicom files, this info is already present in the database.
# Also, we should be sure that they won't leak identifiable information.
# NOTE: Solution:
# We'll anonymize these tags, since the original DICOM files are still stored in the database.
# However, we can export a metadata spreadsheet with these relevant informations if needed for research purposes.
TAGS = {
    "0008,0020": "StudyDate",
    "0008,0080": "InstitutionName",
    "0008,1030": "StudyDescription",
    "0008,103e": "SeriesDescription",
    "0010,0030": "PatientBirthDate",    # In case the PatientAge is not present
    "0010,0040": "PatientSex",
    "0010,1010": "PatientAge",
    "0010,1020": "PatientSize",
    "0010,1030": "PatientWeight",
    "0010,2150": "CountryOfResidence",
    "0010,2152": "RegionOfResidence",
    "0010,2160": "EthnicGroup",
    "0010,2180": "Occupation",
    "0010,21a0": "SmokingStatus",
    "0010,21c0": "PregnancyStatus",
    "0010,21f0": "PatientReligiousPreference",
    "0038,0500": "PatientState",
    # NOTE: Orthanc does not recognize the following names, so its important to use the tag numbers
    "0010,0041": "GenderIdentitySequence",
    "0010,0044": "GenderIdentityCodeSequence",
}


def hash(value: str, limit: int = 32) -> int:
    """
    Generates a SHA-256 hash of the given value and returns an integer representation.
    Args:
        value (str): The input value to hash.
        limit (int): The length of the hash substring to use. Default is 32.
    Returns:
        int: The integer representation of the hash.
    """
    return int(hashlib.sha256(value.encode()).hexdigest()[:limit], 16)


def generate_uid(value: str, secret_key: str = None) -> uuid.UUID:
    """
    Generates a deterministic UUID5 based on the given value and a fixed namespace.
    Args:
        value (str): The input value to base the UID on.
        secret_key (str, optional): A secret key to use for generating the namespace.
            If not provided, it will be read from the ANONYMIZATION_SECRET_KEY environment variable.
    Returns:
        uuid.UUID: The generated UUID5.
    """
    # NOTE: Once set, do not change the secret key, it must be fixed to ensure consistent UIDs across runs
    if not secret_key:
        secret_key = os.getenv("ANONYMIZATION_SECRET_KEY")
        if not secret_key:
            raise ValueError("ANONYMIZATION_SECRET_KEY environment variable is not set, and no secret_key argument was provided.")
    # Create a namespace UUID based on the secret key to ensure consistent UIDs across runs
    NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, secret_key)
    return uuid.uuid5(NAMESPACE, value)


def anonymize_id(original_ui: str, integer: bool = True, secret_key: str = None) -> str:
    """
    Anonymizes a DICOM UID by generating a deterministic UUID5 and converting it to a DICOM UID format.
    Args:
        original_uid (str): The original DICOM UID to anonymize.
        integer (bool): If True, returns the anonymized UID in the format "2.25.<integer>". If False, returns only the UUID string.
        secret_key (str, optional): A secret key to use for generating the namespace for UUID generation.
    Returns:
        str: The anonymized DICOM UID in the format "2.25.<integer>".
    """
    if integer:
        return f"2.25.{generate_uid(original_ui, secret_key).int}"
    return f"{generate_uid(original_ui, secret_key)}"


def anonymize_tags(tags: dict, instance_id: str) -> dict:
    """
    Generates a dictionary of anonymized DICOM tags based on the original tags.
    Args:
        tags (dict): The dictionary of original DICOM tags for the instance.
        instance_id (str): The ID of the DICOM instance (used for error logging).
    Returns:
        dict: A dictionary of anonymized DICOM tags.
    """
    # Check if required identifiers are present
    patient_id = tags.get("PatientID")
    study_uid = tags.get("StudyInstanceUID")
    series_uid = tags.get("SeriesInstanceUID")
    sop_uid = tags.get("SOPInstanceUID")
    if not all([patient_id, study_uid, series_uid, sop_uid]):
        logger.error("Missing required DICOM identifiers for instance %s.", instance_id)
        return None

    patient_name = tags.get("PatientName", "")
    acc_number = tags.get("AccessionNumber", "")
    if not patient_name:
        logger.warning("Missing PatientName for instance %s.", instance_id)
    if not acc_number:
        logger.warning("Missing AccessionNumber for instance %s.", instance_id)
        logger.info("Anonymized value may not be unique.")

    # Prepare replacement values for identifiers and names, and determine which tags to keep
    replace_tags = {
        "PatientName": anonymize_id(patient_id, integer=False),
        "AccessionNumber": anonymize_id(acc_number, integer=False),
        "PatientID": anonymize_id(patient_id),
        "StudyInstanceUID": anonymize_id(study_uid),
        "SeriesInstanceUID": anonymize_id(series_uid),
        "SOPInstanceUID": anonymize_id(sop_uid)
    }
    return replace_tags