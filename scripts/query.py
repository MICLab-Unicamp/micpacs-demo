import os
import sys
sys.path.append(os.getcwd())

import csv
import argparse
from getpass import getpass
from scripts.pacs import MICPACS, MICPACSOrigin, MICPACSAnon, DICOM_TAGS
from utils.logging_config import setup_logging, build_output_filename

import logging
logger = logging.getLogger(__name__)

from dotenv import load_dotenv
load_dotenv()


QUERY_TAGS = list(DICOM_TAGS.keys())


def parse_query_filters(query_args):
    filters = {}
    for item in query_args:
        if "=" not in item:
            raise ValueError(f"Invalid --query value '{item}'. Expected TAG=VALUE.")
        tag, value = item.split("=", 1)
        tag = tag.strip()
        value = value.strip()
        if not tag:
            raise ValueError(f"Invalid --query value '{item}'. Tag cannot be empty.")
        filters[tag] = value
    return filters


def main():
    parser = argparse.ArgumentParser(description="Query DICOM studies from Orthanc PACS by patient criteria.")
    parser.add_argument("query", nargs="+", help="Query parameters in the form TAG=VALUE. E.g. PatientName=John* StudyDate=20200101-20201231 ProtocolName='*VBM 6min_32CH'")
    parser.add_argument("--output", help="Path to the output CSV file. If not specified, the results will be saved in the log directory.", default=None)
    parser.add_argument("--labels", nargs="+", help="Labels to filter the studies. Default is empty list.", default=[])
    parser.add_argument("--labels-constraint", type=str, choices=["All", "Any", "None"], default="All",
                        help="Label constraint: 'All' requires all labels, 'Any' requires at least one, 'None' requires no labels.")
    parser.add_argument("--level", type=str, choices=["patients", "studies", "series", "instances"], default="instances",
                        help="Resource level to query. Default is 'instances'.")
    parser.add_argument("--pacs", type=str, choices=["origin", "anon"], help="PACS to download from: 'origin' or 'anon'. Default is 'origin'.", default="origin")
    parser.add_argument("--base-url", type=str, help="Full Orthanc base URL (overrides host/port).", default=None)
    parser.add_argument("--host", type=str, help="Orthanc host (used when --base-url is not provided).", default="localhost")
    parser.add_argument("--port", type=str, help="Orthanc port (used when --base-url is not provided).", default=None)
    parser.add_argument("--log-dir", type=str, help="Write logs to a file in addition to the terminal.", default="logs/query")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose output with processing details.")
    args = parser.parse_args()

    # Configure logging
    setup_logging(log_dir=args.log_dir, logger_name="query", verbose=args.verbose)
    if args.output:
        output_file = args.output
    else:
        output_file = build_output_filename(log_dir=args.log_dir, log_basename="query-results", file_type="csv")
    os.makedirs(os.path.dirname(output_file), exist_ok=True)

    # Log query info
    logger.info("Starting query for %s", args.level)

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
        args.username = input("Orthanc username: ").strip()
        args.password = getpass("Orthanc password: ")

    pacs: MICPACS = pacs_class[args.pacs](
        base_url=pacs_url,
        user=args.username,
        password=args.password
    )

    if not pacs.test_connection():
        logger.error("Aborting script because PACS connection failed")
        return

    # Build query filters
    try:
        query = parse_query_filters(args.query)
    except ValueError as exc:
        logger.error(str(exc))
        return

    # Execute query
    logger.info("Querying %s with criteria:", args.level)
    if query:
        for key, value in query.items():
            logger.info("\t- %s=%s", key, value)
    if args.labels:
        logger.info("\t- Labels=%s (constraint=%s)", args.labels, args.labels_constraint)
    if not query and not args.labels:
        logger.info("No filters specified, querying all %s", args.level)

    results = pacs.query_resources(
        resource_type=args.level,
        query=query,
        labels=args.labels if args.labels else None,
        constraint=args.labels_constraint
    )

    # Display and save results
    if not results:
        logger.warning("No %s found matching the criteria", args.level)
    else:
        os.makedirs(os.path.dirname(output_file) or ".", exist_ok=True)
        patient_id_column = "patient_id"
        study_id_column = "study_id"
        series_id_column = "series_id"
        instance_id_column = "instance_id"
        IDS_BY_LEVEL = {
            "patients": [patient_id_column],
            "studies": [patient_id_column, study_id_column],
            "series": [patient_id_column, study_id_column, series_id_column],
            "instances": [patient_id_column, study_id_column, series_id_column, instance_id_column],
        }
        id_columns = IDS_BY_LEVEL[args.level]
        fieldnames = id_columns + list(query.keys())
        with open(output_file, "w", newline="", encoding="utf-8") as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
            writer.writeheader()
            for resource_id in results:
                row = pacs.get_parents_ids(args.level, resource_id)
                row = {
                    **{col: row.get(col) for col in id_columns},
                    **{key: query[key] for key in query}
                }
                writer.writerow(row)
                logger.info("%s", resource_id)
        logger.info("Found %s %s", len(results), args.level)
        logger.info("Results saved to %s", os.path.abspath(output_file))

    logger.info("Query finished")


if __name__ == "__main__":
    main()