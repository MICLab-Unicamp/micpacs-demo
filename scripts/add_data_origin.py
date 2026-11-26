import os
import sys
sys.path.append(os.getcwd())

import json
import argparse
import pandas as pd
from datetime import datetime, timezone
from scripts.pacs import MICPACSOrigin
from utils.logging_config import setup_logging, setup_events_logging

import logging
logger = logging.getLogger(__name__)
failed_add_data_origin_logger = logging.getLogger("add_data_origin_failed")

from dotenv import load_dotenv
load_dotenv()


STUDY_ID_COLUMN = "study_id"

STATS = {
    "processed_count": 0,
    "updated_count": 0,
    "failed_count": 0,
}

def record_failed_add_data_origin(study_id: str, error_message: str) -> None:
    """ Append a failed add_data_origin event to a rotating JSONL file. """
    STATS["error_count"] += 1
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "study_id": study_id,
        "error": error_message,
    }
    failed_add_data_origin_logger.info(json.dumps(event, ensure_ascii=False))


def add_data_origin(pacs: MICPACSOrigin, study_id: str, data_origin: str) -> bool:
    """ Add data origin metadata to a study by calling the origin plugin route. """
    try:
        ok = pacs.update_study_metadata_in_micpacs_db(study_id, data_origin=data_origin)
    except Exception as exc:
        logger.exception("Error adding data origin to study %s: %s", study_id, exc)
        return False

    if not ok:
        message = "no response from PACS"
        logger.error("Failed to add data origin to study %s: %s", study_id, message)
        record_failed_add_data_origin(study_id, message)
        return False

    logger.debug("Added data origin to study %s", study_id)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Add a data_origin value to studies listed in a CSV file.")
    parser.add_argument("csv_path", type=str, help="Path to a CSV file with study IDs in the first column.")
    parser.add_argument("data_origin", type=str, help="data_origin value to store for each study.")
    parser.add_argument("--base-url", type=str, default="http://localhost/origin", help="Origin Orthanc base URL.")
    parser.add_argument("--log-dir", type=str, default="logs/add_data_origin", help="Write logs to a file in addition to the terminal.")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose output with processing details.")

    args = parser.parse_args()

    # Configure logging
    setup_logging(log_dir=args.log_dir, logger_name="add_data_origin", verbose=args.verbose)
    setup_events_logging(log_dir=args.log_dir, logger_name="add_data_origin_events")

    admin_username = os.getenv("ORTHANC_ADMIN_USERNAME")
    admin_password = os.getenv("ORTHANC_ADMIN_PASSWORD")

    if not all([admin_username, admin_password]):
        logger.error("Credentials are not fully configured. Please set ORTHANC_ADMIN_USERNAME and ORTHANC_ADMIN_PASSWORD environment variables.")
        return

    # PACS connection
    pacs = MICPACSOrigin(
        base_url=args.base_url,
        user=admin_username,
        password=admin_password,
    )

    if not pacs.test_connection():
        logger.error("Aborting script because PACS connection failed")
        return

    logger.info("Starting data_origin update from CSV: %s", os.path.abspath(args.csv_path))
    logger.info("Using data_origin value: %s", args.data_origin)

    # Load CSV
    df = pd.read_csv(args.csv_path)

    study_ids = set(df[STUDY_ID_COLUMN])

    for study_id in study_ids:
        STATS["processed_count"] += 1
        if add_data_origin(pacs, study_id, args.data_origin):
            STATS["updated_count"] += 1
        else:
            STATS["failed_count"] += 1

    logger.info("Finished data_origin update")
    logger.info(
        "Summary: %s study id(s) processed, %s updated, %s failed",
        STATS["processed_count"],
        STATS["updated_count"],
        STATS["failed_count"],
    )


if __name__ == "__main__":
    main()