import os
import sys
sys.path.append(os.getcwd())

import csv
import argparse
import pandas as pd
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
            raise ValueError(f"Invalid --add-query value '{item}'. Expected TAG=VALUE.")

        tag, value = item.split("=", 1)
        tag = tag.strip()
        value = value.strip()

        if not tag:
            raise ValueError(f"Invalid --add-query value '{item}'. Tag cannot be empty.")

        if tag in filters:
            filters[tag] = f"{filters[tag]}\\{value}"
        else:
            filters[tag] = value

    return filters

def main():
    parser = argparse.ArgumentParser(description="Query Orthanc PACS using a CSV with DICOM tag values as query parameters.")
    parser.add_argument("input", help="Path to a CSV file containing query parameters (e.g. PatientName, StudyDate).")
    parser.add_argument("--output", help="Path to the output CSV file. If not specified, the results will be saved in the log directory.", default=None)
    parser.add_argument("--add-query", action="append", default=[], metavar="TAG=VALUE", help="Additional Orthanc query filter. Can be repeated. E.g. --add-query ProtocolName=*VBM 6min_32CH.")
    parser.add_argument("--pacs", type=str, choices=["origin", "anon"], help="PACS to download from: 'origin' or 'anon'. Default is 'origin'.", default="origin")
    parser.add_argument("--base-url", type=str, help="Full Orthanc base URL (overrides host/port).", default=None)
    parser.add_argument("--host", type=str, help="Orthanc host (used when --base-url is not provided).", default="localhost")
    parser.add_argument("--port", type=str, help="Orthanc port (used when --base-url is not provided).", default=None)
    parser.add_argument("--log-dir", default="logs/retrieve", help="Directory for logs.")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose logging.")
    args = parser.parse_args()

    # Logging
    setup_logging(log_dir=args.log_dir, logger_name="retrieve", verbose=args.verbose)
    if args.output:
        output_path = args.output
    else:
        output_path = build_output_filename(log_dir=args.log_dir, log_basename="retrieve-results", file_type="csv")
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    # Log retrieve info
    logger.info("Starting retrieve with input=%s, output=%s, pacs=%s", args.input, output_path, args.pacs)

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

    # Load CSV
    df = pd.read_csv(args.input)
    logger.info("Loaded %d rows from CSV", len(df))

    try:
        fixed_filters = parse_query_filters(args.add_query)
    except ValueError as exc:
        logger.error(str(exc))
        return

    for tag in fixed_filters:
        if tag not in QUERY_TAGS:
            logger.warning(f"Warning: Query filter tag '{tag}' is not in the list of supported QUERY_TAGS: {QUERY_TAGS}")
        else:
            df[tag] = fixed_filters[tag]

    # Determine which CSV columns are valid query tags (and non-empty)
    queryable_cols = [c for c in df.columns if c in QUERY_TAGS]

    if not queryable_cols:
        logger.error("Input CSV has no columns matching QUERY_TAGS: %s", QUERY_TAGS)
        return

    # Deduplicate by the set of queryable columns present
    unique_queries = df.drop_duplicates(subset=queryable_cols)

    logger.info("Queryable columns: %s", queryable_cols)
    logger.info("Unique queries after deduplication: %d", len(unique_queries))

    # Set up metadata CSV
    patient_id_column = "patient_id"
    study_id_column = "study_id"
    series_id_column = "series_id"
    instance_id_column = "instance_id"
    fieldnames = [patient_id_column, study_id_column, series_id_column, instance_id_column] + list(df.columns)
    csv_file = open(output_path, "a", newline="", encoding="utf-8")
    writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
    writer.writeheader()

    unique_instance_ids = set()

    # Iterate over CSV rows
    for row in unique_queries.itertuples(index=False):
        # Build query dict from available queryable columns in this row
        query = {}
        for col in queryable_cols:
            try:
                value = getattr(row, col)
            except AttributeError:
                # Skip columns that are not accessible as attributes
                value = None

            if pd.isna(value) or value is None:
                continue

            query[col] = str(value)

        if not query:
            logger.debug("Skipping row with no valid queryable values: %s", row)
            continue

        logger.debug("Querying with: %s", query)

        instance_ids = pacs.query_resources(resource_type="instances", query=query)

        if not instance_ids:
            logger.debug("No instances found for query: %s", query)
            continue

        logger.info(f"Found {len(instance_ids)} instances.")

        for instance_id in instance_ids:
            ids = pacs.get_parents_ids("instances", instance_id)
            ids = {
                patient_id_column: ids.get("patient_id"),
                study_id_column: ids.get("study_id"),
                series_id_column: ids.get("series_id"),
                instance_id_column: instance_id,
            }
            metadata_row = row._asdict()
            metadata_row.update(query)
            writer.writerow({**ids, **metadata_row})

        unique_instance_ids.update(instance_ids)
        logger.debug(f"Found {len(instance_ids)} instances.")

    # Close CSV file
    csv_file.close()

    # Show summary
    logger.info("Retrieve finished")
    logger.info("Total unique instance IDs found: %d", len(unique_instance_ids))
    logger.info("Results saved to %s", output_path)


if __name__ == "__main__":
    main()