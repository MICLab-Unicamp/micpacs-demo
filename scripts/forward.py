import os
import sys
sys.path.append(os.getcwd())

import json
import argparse
import pandas as pd
from getpass import getpass
from datetime import datetime, timezone
from scripts.pacs import MICPACSOrigin
from utils.logging_config import setup_logging, setup_events_logging

import logging
logger = logging.getLogger(__name__)
failed_forwards_logger = logging.getLogger("forward-failed")

from dotenv import load_dotenv
load_dotenv()

STATS = {
    "processed_instances_count": 0,
    "forwarded_instances_count": 0,
    "error_count": 0,
}


def record_failed_forward(instance_id: str, error_message: str) -> None:
    """ Append a failed forward event to a rotating JSONL file. """
    STATS["error_count"] += 1
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "instance_id": instance_id,
        "error": error_message,
    }
    failed_forwards_logger.info(json.dumps(event, ensure_ascii=False))


def forward_instance(pacs: MICPACSOrigin, instance_id: str, force: bool) -> bool:
    """ Forward one instance by calling the origin plugin route. """
    STATS["processed_instances_count"] += 1

    try:
        ok = pacs.anonymize_and_forward_instance(instance_id, force=force)
    except Exception as exc:
        logger.exception("Error forwarding instance %s: %s", instance_id, exc)
        record_failed_forward(instance_id, str(exc))
        return False

    if not ok:
        message = "no response from PACS"
        logger.error("Failed to forward instance %s: %s", instance_id, message)
        record_failed_forward(instance_id, message)
        return False

    logger.debug("Forwarded instance %s", instance_id)
    STATS["forwarded_instances_count"] += 1
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Forward origin instances using the plugin route /micpacs/instances/(.*)/anonymize-and-forward.")
    parser.add_argument("--input", type=str, help="Path to a CSV file containing Orthanc instance IDs to forward. If omitted, all origin instances are forwarded.", default=None)
    parser.add_argument("--level", type=str, choices=["instances", "series", "studies", "patients"], help="Level of forwarding.", default="instances")
    parser.add_argument("--column", type=str, help="Column name in the CSV file that contains the resource IDs.", default="instance_id")
    parser.add_argument("--force", action="store_true", help="Force forwarding even if instances were already forwarded before.")
    parser.add_argument("--base-url", type=str, help="Full Orthanc base URL (overrides host/port).", default=None)
    parser.add_argument("--host", type=str, help="Orthanc host (used when --base-url is not provided).", default="localhost")
    parser.add_argument("--port", type=str, help="Orthanc port (used when --base-url is not provided).", default=None)
    parser.add_argument("--log-dir", type=str, help="Write logs to a file in addition to the terminal.", default="logs/forward")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose output with processing details.")
    args = parser.parse_args()

    # Configure logging
    setup_logging(log_dir=args.log_dir, logger_name="forward", verbose=args.verbose)
    setup_events_logging(log_dir=args.log_dir, logger_name="forward-failed")

    # Log forwarding info
    logger.info("Starting instance forwarding")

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

    # Get instance IDs to forward
    if args.input:
        # instance_id_column = "instance_id"
        # input_path = os.path.abspath(args.input)
        # logger.info("Loading instance IDs from CSV %s", input_path)
        # df = pd.read_csv(input_path)
        # logger.info("CSV file loaded with %d rows", len(df))
        # if instance_id_column not in df.columns:
        #     logger.error(f"CSV file must contain '{instance_id_column}' column")
        #     return
        # instance_ids = df[instance_id_column].astype(str).tolist()
        all_instance_ids = []
        input_path = os.path.abspath(args.input)
        logger.info("Loading instance IDs from CSV %s", input_path)
        df = pd.read_csv(input_path)
        logger.info("CSV file loaded with %d rows", len(df))
        if args.column not in df.columns:
            logger.error(f"CSV file must contain '{args.column}' column")
            return

        if args.level == "instance":
            all_instance_ids = df[args.column].astype(str).tolist()

        else:   # patients, series, or studies
            resource_ids = df[args.column].astype(str).tolist()
            for resource_id in resource_ids:
                instances = pacs.api_get(f"/{args.level}/{resource_id}/instances", decode_response=True)
                instances_ids = [inst["ID"] for inst in instances]
                all_instance_ids.extend(instances_ids)
    else:
        logger.info("No ids file provided. Listing all instances.")
        all_instance_ids = pacs.list_resources("instances")

    if not all_instance_ids:
        logger.warning("No instance IDs to forward")
        return

    # Forwarding instances
    logger.info("Starting forwarding of %s instance(s)", len(all_instance_ids))
    for instance_id in all_instance_ids:
        forward_instance(pacs, instance_id, force=args.force)

    # Show summary
    logger.info("Forwarding finished")
    logger.info(
        "Summary: %s instance(s) processed, %s forwarded, %s error(s)",
        STATS["processed_instances_count"],
        STATS["forwarded_instances_count"],
        STATS["error_count"],
    )


if __name__ == "__main__":
    main()