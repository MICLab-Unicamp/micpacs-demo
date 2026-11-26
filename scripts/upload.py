import os
import sys
sys.path.append(os.getcwd())

import re
import json
import argparse
import bz2
import gzip
import tarfile
import zipfile
from io import BytesIO
from datetime import datetime, timezone
from getpass import getpass
from pydicom import dcmread
from pydicom.dataset import FileDataset
from pydicom.errors import InvalidDicomError
from utils.logging_config import setup_logging, setup_events_logging
from scripts.pacs import MICPACSOrigin

import logging
logger = logging.getLogger(__name__)
failed_uploads_logger = logging.getLogger("upload-failed")

from dotenv import load_dotenv
load_dotenv()

STATS = {
    "processed_files_count": 0,
    "uploaded_dicom_count": 0,
    "skipped_anon_dicom_count": 0,
    "forwarded_dicom_count": 0,
    "added_data_origin_count": 0,
    "error_count": 0,
}

SKIP_ANONYMIZED = False
FORWARD = False
DATA_ORIGIN = None
STUDY_ATTRIBUTES = None


def record_failed_upload(file_path: str, error_message: str, source_type: str) -> None:
    """ Append a failed upload event to a JSONL file. """
    STATS["error_count"] += 1
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "file_path": file_path,
        "source_type": source_type,
        "error": error_message,
    }
    failed_uploads_logger.info(json.dumps(event, ensure_ascii=False))


def uploading_info(path: str, size_bytes: int) -> None:
    """ Log basic upload info for a file. """
    logger.info("Uploading: %s (%.2f MB)", path, size_bytes / (1024 * 1024))


def read_dicom_bytes(data: bytes) -> FileDataset | None:
    """ Read a DICOM file from bytes. """
    try:
        return dcmread(BytesIO(data), stop_before_pixels=True, force=False)
    except (InvalidDicomError, TypeError, ValueError):
        return None


def is_dicom_bytes(data: bytes) -> bool:
    """ Return True when payload can be parsed as DICOM by pydicom. """
    return read_dicom_bytes(data) is not None


def normalize_text(value: object) -> str:
    """ Convert a value to a stripped string, treating None as empty. """
    return "" if value is None else str(value).strip()


def parse_attribute_filter(item: str) -> tuple[str, str]:
    """ Parse one study attribute in KEY=VALUE format. """
    if "=" not in item:
        raise argparse.ArgumentTypeError(f"invalid attribute '{item}'. Expected KEY=VALUE.")
    key, value = item.split("=", 1)
    key = key.strip()
    value = value.strip()
    if not key:
        raise argparse.ArgumentTypeError("attribute key cannot be empty")
    return key, value


def is_anonymized_dicom(dicom: FileDataset) -> tuple[bool, str]:
    """ Basic check for whether a DICOM file is anonymized. """

    # Check for standard DICOM de-identification metadata fields
    # - "PatientIdentityRemoved",               (0012,0062) - should be "YES" for anonymized files
    # - "DeidentificationMethod",               (0012,0063) - may contain method description for anonymized files
    # - "DeidentificationMethodCodeSequence",   (0012,0064) - may contain method code for anonymized files
    patient_identity_removed = normalize_text(dicom.get("PatientIdentityRemoved", "")).lower()
    if patient_identity_removed in ["yes", "y", "true", "1"]:
        return True, "PatientIdentityRemoved is set"
    deident_method = dicom.get("DeidentificationMethod", None)
    deident_method_code_seq = dicom.get("DeidentificationMethodCodeSequence", None)
    if deident_method is not None or deident_method_code_seq is not None:
        return True, "DICOM de-identification metadata is present"

    # Check for empty values
    # "PatientName", "PatientID", and "PatientBirthDate" are commonly anonymized by being set to empty strings
    patient_name = normalize_text(dicom.get("PatientName", ""))
    patient_id = normalize_text(dicom.get("PatientID", ""))
    patient_birth_date = normalize_text(dicom.get("PatientBirthDate", ""))
    if not patient_name or not patient_id or not patient_birth_date:
        missing = []
        if not patient_name:
            missing.append("PatientName")
        if not patient_id:
            missing.append("PatientID")
        if not patient_birth_date:
            missing.append("PatientBirthDate")
        return True, "Found empty value for: " + ", ".join(missing)

    # TODO: Add more heuristics if needed

    return False, "No clear anonymization indicators found"


def forward_instance(pacs: MICPACSOrigin, instance_id: str) -> bool:
    """ Forward one instance by calling the origin plugin route. """
    try:
        ok = pacs.anonymize_and_forward_instance(instance_id)
    except Exception as exc:
        logger.exception("Error forwarding instance %s: %s", instance_id, exc)
        return False

    if not ok:
        message = "no response from PACS"
        logger.error("Failed to forward instance %s: %s", instance_id, message)
        return False

    logger.debug("Forwarded instance %s", instance_id)
    STATS["forwarded_dicom_count"] += 1
    return True


def update_study_metadata(
    pacs: MICPACSOrigin,
    study_id: str,
    data_origin: str | None = None,
    attributes: dict | None = None,
) -> bool:
    """
    Add data origin and/or custom attributes to a study.
    """
    try:
        ok = pacs.update_study_metadata_in_micpacs_db(
            study_id,
            data_origin=data_origin,
            attributes=attributes,
        )
    except Exception as exc:
        logger.exception("Error updating metadata for study %s: %s", study_id, exc)
        return False

    if not ok:
        message = "no response from PACS"
        logger.error("Failed to update metadata for study %s: %s", study_id, message)
        return False

    logger.debug("Updated metadata for study %s", study_id)
    if data_origin is not None:
        STATS["added_data_origin_count"] += 1
    return True


def upload_dicom(pacs: MICPACSOrigin, file_path: str, data: bytes) -> bool:
    """
    Upload a DICOM file to PACS.
    Returns True if upload was successful, False otherwise.
    """
    try:
        response = pacs.upload_instance(data, upload_path=file_path)
        if not response:
            logger.error("Failed to upload %s: no response from PACS", file_path)
            record_failed_upload(file_path, "no response from PACS", "dicom")
            return False
    except Exception as exc:
        logger.exception("Error uploading %s: %s", file_path, exc)
        record_failed_upload(file_path, str(exc), "dicom")
        return False

    STATS["uploaded_dicom_count"] += 1
    patient_id = response.get("ParentPatient")
    study_id = response.get("ParentStudy")
    series_id = response.get("ParentSeries")
    instance_id = response.get("ID")

    logger.debug(
        "Uploaded %s | Orthanc IDs - Patient: %s, Study: %s, Series: %s, Instance: %s",
        os.path.basename(file_path),
        patient_id,
        study_id,
        series_id,
        instance_id,
    )

    if FORWARD:
        forward_instance(pacs, instance_id)

    if study_id and (DATA_ORIGIN or STUDY_ATTRIBUTES):
        update_study_metadata(
            pacs,
            study_id,
            data_origin=DATA_ORIGIN,
            attributes=STUDY_ATTRIBUTES,
        )

    return True


def upload_file(pacs: MICPACSOrigin, file_path: str, data: bytes) -> bool:
    """ Upload a single DICOM file or an in-memory DICOM payload. """
    STATS["processed_files_count"] += 1
    try:
        uploading_info(file_path, len(data))

        dicom = read_dicom_bytes(data)
        if dicom is None:
            message = "ignored file: payload is not DICOM"
            logger.error("Skipping non-DICOM content: %s", file_path)
            record_failed_upload(file_path, message, "file")
            return False

        if SKIP_ANONYMIZED:
            is_anonymized, reason = is_anonymized_dicom(dicom)
            if is_anonymized:
                message = f"ignored anonymized DICOM: {reason}"
                logger.error("Skipping anonymized DICOM %s (%s)", file_path, reason)
                record_failed_upload(file_path, message, "dicom")
                STATS["skipped_anon_dicom_count"] += 1
                return False

        uploaded = upload_dicom(pacs, file_path, data)
        if not uploaded:
            return False

    except Exception as exc:
        logger.exception("Error processing file %s: %s", file_path, exc)
        record_failed_upload(file_path, str(exc), "file")
        return False


def upload_gzip(pacs: MICPACSOrigin, file_path: str) -> bool:
    """ Extract and upload DICOM files from a gzip archive. """
    try:
        with gzip.open(file_path, 'rb') as f:
            data = f.read()
        return upload_file(pacs, file_path, data=data)
    except Exception as exc:
        logger.exception("Error processing gzip %s: %s", file_path, exc)
        record_failed_upload(file_path, str(exc), "gzip")
        return False


def upload_bzip2(pacs: MICPACSOrigin, file_path: str) -> bool:
    """ Extract and upload DICOM files from a bzip2 archive. """
    try:
        with bz2.BZ2File(file_path, 'rb') as f:
            data = f.read()
        return upload_file(pacs, file_path, data=data)
    except Exception as exc:
        logger.exception("Error processing bzip2 %s: %s", file_path, exc)
        record_failed_upload(file_path, str(exc), "bzip2")
        return False


def upload_tar(pacs: MICPACSOrigin, file_path: str, tar_mode: str) -> int:
    """ Extract and upload DICOM files from a tar archive. """
    count = 0
    try:
        logger.info("Processing tar archive: %s", file_path)
        with tarfile.open(file_path, tar_mode) as tar:
            for item in tar:
                try:
                    if not check_extension(item.name):
                        continue
                    if item.isreg():
                        f = tar.extractfile(item)
                        if f is None:
                            logger.error("Error processing file %s in tar %s: could not extract file object", item.name, file_path)
                            record_failed_upload(os.path.join(file_path, item.name), "could not extract file object", "tar-entry")
                            continue
                        data = f.read()
                        f.close()
                        data_path = os.path.join(file_path, item.name)
                        if upload_file(pacs, data_path, data=data):
                            count += 1
                except Exception as exc:
                    logger.exception("Error processing file %s in tar %s: %s", item.name, file_path, exc)
                    record_failed_upload(os.path.join(file_path, item.name), str(exc), "tar-entry")
    except Exception as exc:
        logger.exception("Error processing tar %s: %s", file_path, exc)
        record_failed_upload(file_path, str(exc), "tar-archive")
    return count


def upload_zip(pacs: MICPACSOrigin, file_path: str) -> int:
    """ Extract and upload DICOM files from a ZIP archive. """
    count = 0
    try:
        logger.info("Processing ZIP archive: %s", file_path)
        with zipfile.ZipFile(file_path, 'r') as zf:
            for item in zf.infolist():
                try:
                    if not check_extension(item.filename):
                        continue
                    if item.file_size > 0:
                        data = zf.read(item.filename)
                        data_path = os.path.join(file_path, item.filename)
                        if upload_file(pacs, data_path, data=data):
                            count += 1
                except Exception as exc:
                    logger.exception("Error processing file %s in ZIP %s: %s", item.filename, file_path, exc)
                    record_failed_upload(os.path.join(file_path, item.filename), str(exc), "zip-entry")
    except Exception as exc:
        logger.exception("Error processing ZIP %s: %s", file_path, exc)
        record_failed_upload(file_path, str(exc), "zip-archive")
    return count


def check_extension(file_path: str) -> bool:
    """
    Check if the file has a unsupported extension for upload.
    If the file has a common unsupported extension (probably heavy), log an error and record a failed upload event.
    Else, return True to indicate that the file can be processed for upload.
    """
    unsupported_extensions = (
        ".nii",
        ".nii.gz",
        ".mgz",
        ".mgh",
        ".mnc",
        ".mnc.gz",
    )
    if file_path.lower().endswith(unsupported_extensions):
        message = f"ignored file: unsupported extension {os.path.splitext(file_path)[1]}"
        logger.error("Skipping non-DICOM content: %s", file_path)
        record_failed_upload(file_path, message, "file")
        return False
    return True


def process_file(pacs: MICPACSOrigin, file_path: str) -> int:
    """ Determine file type and process it; validate data for DICOM uploads. """
    file_lower = file_path.lower()
    if not check_extension(file_lower):
        return False
    if file_lower.endswith('.tar.bz2'):
        return upload_tar(pacs, file_path, 'r:bz2')
    elif file_lower.endswith('.tar.gz'):
        return upload_tar(pacs, file_path, 'r:gz')
    elif file_lower.endswith('.zip'):
        return upload_zip(pacs, file_path)
    elif file_lower.endswith('.tar'):
        return upload_tar(pacs, file_path, 'r')
    elif file_lower.endswith('.bz2'):
        return upload_bzip2(pacs, file_path)
    elif file_lower.endswith('.gz'):
        return upload_gzip(pacs, file_path)
    else:
        # Try any other file as a potential DICOM payload (some DICOM files have no .dcm extension)
        try:
            with open(file_path, "rb") as f:
                data = f.read()
        except Exception as exc:
            logger.exception("Error reading file %s: %s", file_path, exc)
            record_failed_upload(file_path, str(exc), "file-read")
            return 0
        return 1 if upload_file(pacs, file_path, data) else 0


def main():
    parser = argparse.ArgumentParser(description="Upload DICOM studies to Orthanc PACS. Supports individual DICOM files and compressed archives (.tar.gz, .tar.bz2, .zip, .tar, .bz2, .gz).")
    parser.add_argument("input", nargs="+", type=str, help="One or more paths to directories or files to upload.")
    parser.add_argument("--skip-anon", action="store_true", help="Skip files that appear to be anonymized DICOMs based on heuristics.")
    parser.add_argument("--forward", action="store_true", help="Forward successfully uploaded DICOM metadata to the anon pacs.")
    parser.add_argument("--data-origin", type=str, help="Specify the data origin to store in micpacs-db study metadata.")
    parser.add_argument("--attributes", nargs="+", type=parse_attribute_filter, metavar="KEY=VALUE", help="Study metadata attributes, e.g. --attributes project=demo sample=true.")
    parser.add_argument("--base-url", type=str, help="Full Orthanc base URL (overrides host/port).", default=None)
    parser.add_argument("--host", type=str, help="Orthanc host (used when --base-url is not provided).", default="localhost")
    parser.add_argument("--port", type=str, help="Orthanc port (used when --base-url is not provided).", default=None)
    parser.add_argument("--log-dir", type=str, help="Write logs to a file in addition to the terminal.", default="logs/upload")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose output with processing details.")
    args = parser.parse_args()

    # Configure logging
    logger_file_path = setup_logging(log_dir=args.log_dir, logger_name="upload", verbose=args.verbose)
    failed_upload_file_path = setup_events_logging(log_dir=args.log_dir, logger_name="upload-failed")

    # Log upload info
    input_paths = [os.path.abspath(path) for path in args.input]
    logger.info("Starting upload from %s", ", ".join(input_paths))
    logger.info("upload log file: %s", logger_file_path)
    logger.info("upload-failed log file: %s", failed_upload_file_path)

    # Determine base_url
    if args.base_url:
        pacs_url = args.base_url.rstrip('/') + f"/origin"
    else:
        if args.port:
            pacs_url = f"http://{args.host}:{args.port}/origin"
        else:
            pacs_url = f"http://{args.host}/origin"

    logger.info("Using PACS URL: %s", pacs_url)

    # Determine credentials
    args.username = os.getenv("ORTHANC_ADMIN_USERNAME", None)
    args.password = os.getenv("ORTHANC_ADMIN_PASSWORD", None)
    if not args.username or not args.password:
        args.username = input("Orthanc username: ").strip()
        args.password = getpass("Orthanc password: ")

    # PACS connection
    pacs = MICPACSOrigin(
        base_url=pacs_url,
        user=args.username,
        password=args.password
    )

    if not pacs.test_connection():
        logger.error("Aborting script because PACS connection failed")
        return

    # Set global flag for skipping anonymized DICOMs based on heuristics
    global SKIP_ANONYMIZED
    SKIP_ANONYMIZED = args.skip_anon
    if SKIP_ANONYMIZED:
        logger.info("Anonymization filtering is ENABLED: files that appear to be anonymized DICOMs will be skipped")
    else:
        logger.info("Anonymization filtering is DISABLED: all files that can be parsed as DICOM will be uploaded regardless of potential anonymization indicators")

    # Set global flag for anonymize-and-forward behavior
    global FORWARD
    FORWARD = args.forward
    if FORWARD:
        logger.info("Forwarding is ENABLED: uploaded DICOMs will be forwarded to the anon PACS")
    else:
        logger.info("Forwarding is DISABLED: uploaded DICOMs will not be forwarded to the anon PACS")

    # Set global variable for data origin
    global DATA_ORIGIN
    DATA_ORIGIN = args.data_origin
    if DATA_ORIGIN:
        logger.info("Data origin is set to '%s': this will be included in the DICOM metadata for provenance tracking", DATA_ORIGIN)
    else:
        logger.info("Data origin is not set: DICOM metadata will not include a data origin value for provenance tracking")

    global STUDY_ATTRIBUTES
    STUDY_ATTRIBUTES = dict(args.attributes or [])
    if len(STUDY_ATTRIBUTES) != len(args.attributes or []):
        parser.error("--attributes cannot contain duplicate keys")
    if STUDY_ATTRIBUTES:
        logger.info("Study metadata attributes will be added: %s", json.dumps(STUDY_ATTRIBUTES, ensure_ascii=False))

    # Process input path
    for input_path in input_paths:
        # If it's a directory, recursively scan for files
        if os.path.isdir(input_path):
            logger.info("Scanning directory for input files")
            for root, dirs, files in os.walk(input_path):
                dirs.sort()
                for file in sorted(files):
                    file_path = os.path.join(root, file)
                    absolute_path = os.path.abspath(file_path)
                    process_file(
                        pacs=pacs,
                        file_path=absolute_path,
                    )
        # If it's a single file, process it directly
        elif os.path.isfile(input_path):
            process_file(pacs=pacs, file_path=input_path)
        else:
            logger.error("Input path does not exist or is not accessible")

    # If there were no failed uploads, remove the empty log file
    if os.path.exists(failed_upload_file_path) and os.path.getsize(failed_upload_file_path) == 0:
        os.remove(failed_upload_file_path)
        logger.info("No failed uploads recorded, deleted empty log file: %s", failed_upload_file_path)

    # Show summary
    logger.info("Upload finished")
    logger.info(
        "Summary:\n"
        "%s source file(s) processed, %s DICOM instance(s) uploaded, %s error(s) recorded",
        STATS["processed_files_count"],
        STATS["uploaded_dicom_count"],
        STATS["error_count"],
    )
    if SKIP_ANONYMIZED:
        logger.info("%s DICOM instance(s) skipped due to anonymization indicators", STATS["skipped_anon_dicom_count"])
    if FORWARD:
        logger.info("%s DICOM instance(s) forwarded to anon PACS", STATS["forwarded_dicom_count"])
    if DATA_ORIGIN:
        logger.info("Data origin metadata added %s time(s)", STATS["added_data_origin_count"])

if __name__ == "__main__":
    main()