import os
import sys
sys.path.append(os.getcwd())

import csv
import json
import argparse
import pandas as pd
from getpass import getpass
from datetime import datetime, timezone
from scripts.pacs import MICPACS, MICPACSOrigin, MICPACSAnon, DICOM_TAGS
from utils.logging_config import setup_logging, setup_events_logging

import logging
logger = logging.getLogger(__name__)
failed_downloads_logger = logging.getLogger("download-failed")

from dotenv import load_dotenv
load_dotenv()


STATS = {
    "processed_instances_count": 0,
    "downloaded_instances_count": 0,
    "error_count": 0,
}


def record_failed_download(instance_id: str, error_message: str) -> None:
    """ Append a failed download event to a rotating JSONL file. """
    STATS["error_count"] += 1
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "instance_id": instance_id,
        "error": error_message,
    }
    failed_downloads_logger.info(json.dumps(event, ensure_ascii=False))


def read_instance_ids_from_file(file_path: str) -> list[str]:
    """ Read instance IDs from a text file (one ID per line). """
    ids: list[str] = []
    with open(file_path, "r", encoding="utf-8") as handle:
        for line in handle:
            item = line.strip()
            if not item:
                continue
            ids.append(item)
    return ids


def extract_tags(dicom_tags: dict, tags_to_extract: list[str]) -> dict:
    """
    Extracts metadata from DICOM tags to create a row for the metadata CSV.
    Args:
        dicom_tags (dict): The the DICOM tags dictionary from Orthanc ({tag_name: value}).
        tags_to_extract (list[str]): List of tag names to extract.
    Returns:
        dict: A dictionary with metadata fields.
    """
    row = {}
    for tag_name in tags_to_extract:
        # Try to get the value using the tag name
        value = dicom_tags.get(tag_name, "")
        row[tag_name] = value
    return row


def main():
    parser = argparse.ArgumentParser(description="Download DICOM studies from Orthanc PACS.")
    parser.add_argument("output", type=str, help="Directory to save downloaded DICOM files.")
    parser.add_argument("--input", type=str, help="Path to a CSV file containing Orthanc instance IDs to download. Careful: if omitted, all origin instances are downloaded.", default=None)
    parser.add_argument("--dicom-tags", nargs="+", help="List of DICOM tags to extract.", default=[])
    parser.add_argument("--pacs", type=str, choices=["origin", "anon"], help="PACS to download from: 'origin' or 'anon'. Default is 'origin'.", default="origin")
    parser.add_argument("--base-url", type=str, help="Full Orthanc base URL (overrides host/port).", default=None)
    parser.add_argument("--host", type=str, help="Orthanc host (used when --base-url is not provided).", default="localhost")
    parser.add_argument("--port", type=str, help="Orthanc port (used when --base-url is not provided).", default=None)
    parser.add_argument("--log-dir", type=str, help="Directory to save log files in addition to terminal output.", default="logs/download")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose output with processing details.")
    args = parser.parse_args()

    # Configure logging
    setup_logging(log_dir=args.log_dir, logger_name="download", verbose=args.verbose)
    setup_events_logging(log_dir=args.log_dir, logger_name="download-failed")

    # Log download info
    output_path = os.path.abspath(args.output)
    os.makedirs(output_path, exist_ok=True)
    logger.info("Starting download to %s from %s PACS", output_path, args.pacs)

    # PACS connection
    pacs_class = {
        "origin": MICPACSOrigin,
        "anon": MICPACSAnon,
    }

    # Determine base_url
    if args.base_url:
        pacs_url = args.base_url.rstrip('/') + f"/{args.pacs}"
    else:
        if args.port:
            pacs_url = f"http://{args.host}:{args.port}/{args.pacs}"
        else:
            pacs_url = f"http://{args.host}/{args.pacs}"

    logger.info("Using PACS URL: %s", pacs_url)

    # Determine credentials
    args.username = os.getenv("ORTHANC_ADMIN_USERNAME", None)
    args.password = os.getenv("ORTHANC_ADMIN_PASSWORD", None)
    if not args.username or not args.password:
        args.user = input("Orthanc username: ").strip()
        args.password = getpass("Orthanc password: ")

    pacs: MICPACS = pacs_class[args.pacs](
        base_url=pacs_url,
        user=args.username,
        password=args.password
    )

    if not pacs.test_connection():
        logger.error("Aborting download because PACS connection failed")
        return

    TAGS = [tag for tag in args.dicom_tags if tag in list(DICOM_TAGS.keys())]
    patient_id_column = "patient_id"
    study_id_column = "study_id"
    series_id_column = "series_id"
    instance_id_column = "instance_id"
    if args.input:
        input_path = os.path.abspath(args.input)
        logger.info("Loading instance IDs from CSV file %s", input_path)
        df = pd.read_csv(input_path)
        logger.info("CSV file loaded with %d rows", len(df))
        if instance_id_column not in df.columns:
            logger.error(f"CSV file must contain '{instance_id_column}' column")
            return
        base_columns = list(df.columns)
        # Remove any columns that overlap with the DICOM tags to avoid duplicates in the output CSV
        for base_col in base_columns:
            if base_col in TAGS:
                base_columns.remove(base_col)
        new_columns = ["dicom_path"] + TAGS
        fieldnames = base_columns + new_columns
    else:
        logger.warning("No input file provided. This will try to download all instances from the PACS, which may take a long time and consume a lot of storage.")
        instance_ids = pacs.list_resources("instances")
        rows = []
        for instance_id in instance_ids:
            parents_ids = pacs.get_parents_ids("instances", instance_id)
            r = {
                patient_id_column: parents_ids.get("patient_id"),
                study_id_column: parents_ids.get("study_id"),
                series_id_column: parents_ids.get("series_id"),
                instance_id_column: instance_id,
            }
            rows.append(r)
        df = pd.DataFrame(rows)
        fieldnames = [patient_id_column, study_id_column, series_id_column, instance_id_column, "dicom_path"] + TAGS

    # Set up metadata CSV
    metadata_path = os.path.join(output_path, "metadata.csv")
    os.makedirs(os.path.dirname(metadata_path), exist_ok=True)

    if os.path.exists(metadata_path):
        logger.warning("Metadata CSV already exists at %s.", metadata_path)
        return

    csv_file = open(metadata_path, "a", newline="", encoding="utf-8")
    writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
    writer.writeheader()

    # Downloading instances
    logger.info("Downloading %d instances", len(df))
    for row in df.itertuples(index=False):
        STATS["processed_instances_count"] += 1

        # Download instance
        instance_id = getattr(row, instance_id_column)
        series_id = getattr(row, series_id_column, None)
        study_id = getattr(row, study_id_column, None)
        patient_id = getattr(row, patient_id_column, None)

        if not series_id or not study_id or not patient_id:
            parents_ids = pacs.get_parents_ids("instances", instance_id)
            patient_id = parents_ids.get("patient_id", patient_id)
            study_id = parents_ids.get("study_id", study_id)
            series_id = parents_ids.get("series_id", series_id)

        instance_dir = os.path.join(output_path, f"patient_{patient_id}", f"study_{study_id}", f"series_{series_id}")

        logger.info("Downloading instance %s (%d/%d)", instance_id, STATS["processed_instances_count"], len(df))
        downloaded = pacs.download_instance(instance_id, instance_dir)

        # Check if download was successful
        if not downloaded:
            logger.error("Failed to download instance %s", instance_id)
            record_failed_download(instance_id, "Failed to download instance")
            continue

        # Log successful download and update stats
        logger.debug("Downloaded instance %s", instance_id)
        STATS["downloaded_instances_count"] += 1

        dicom_path = os.path.join(instance_dir, f"{instance_id}.dcm")
        if TAGS:
            dicom_tags = pacs.get_original_tags(instance_id)
            tags_dict = extract_tags(dicom_tags, TAGS)
        else:
            tags_dict = {}
        metadata_row = {"dicom_path": dicom_path, **row._asdict(), **tags_dict}
        writer.writerow(metadata_row)
        logger.debug("Metadata extracted for instance %s", instance_id)
        

    # Close CSV file
    csv_file.close()

    # Show summary
    logger.info("Download finished")
    logger.info(
        "Summary: %s instance(s) processed, %s downloaded, %s error(s)",
        STATS["processed_instances_count"],
        STATS["downloaded_instances_count"],
        STATS["error_count"],
    )
    logger.info("Metadata saved to %s", metadata_path)


if __name__ == "__main__":
    main()