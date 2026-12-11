"""Match target DICOM series to similar control series from the PACS."""

import argparse
import logging
import os
import sys
from getpass import getpass

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns
from dotenv import load_dotenv

sys.path.append(os.getcwd())

from scripts.pacs import DICOM_TAGS, MICPACSOrigin
from utils.logging_config import build_output_filename, setup_logging

load_dotenv()
logger = logging.getLogger(__name__)

DEFAULT_REQUESTED_TAGS = ["PatientSex", "PatientAge", "StudyDescription"]


def parse_query_filters(query_args: list[str]) -> dict[str, str]:
    """
    Parse DICOM tags or custom study metadata filters as TAG=VALUE arguments.
    """
    filters = {}
    for item in query_args:
        if "=" not in item:
            raise ValueError(f"Invalid query '{item}'. Expected TAG=VALUE.")
        tag, value = (part.strip() for part in item.split("=", 1))
        if not tag or not value:
            raise ValueError(f"Invalid query '{item}'. Tag and value cannot be empty.")
        filters[tag] = value
    return filters


def get_orthanc_ids(pacs: MICPACSOrigin, series_id: str) -> dict:
    """
    Get the original and anonymized Orthanc IDs for a given series ID.
    Args:
        series_id (str): The series ID to query.
    Returns:
        dict: A dictionary containing the original and anonymized Orthanc IDs.
    """
    original_ids = pacs.get_parents_ids("series", series_id)
    anonymized_ids = pacs.get_anonymized_orthanc_ids("series", series_id)
    return {
        "original_orthanc_patient_id": original_ids.get("patient_id"),
        "original_orthanc_study_id": original_ids.get("study_id"),
        "original_orthanc_series_id": original_ids.get("series_id"),
        "anonymized_orthanc_patient_id": anonymized_ids.get("patient_id"),
        "anonymized_orthanc_study_id": anonymized_ids.get("study_id"),
        "anonymized_orthanc_series_id": anonymized_ids.get("series_id"),
    }


def set_ids(df: pd.DataFrame, start_id: int = 1) -> pd.DataFrame:
    """
    Set the IDs in the DataFrame based on the unique series IDs.
    Args:
        df (pd.DataFrame): The input DataFrame containing the series information.
        start_id (int, optional): The starting ID. Defaults to 1.
    Returns:
        pd.DataFrame: The DataFrame with updated IDs.
    """
    unique_series = df["original_orthanc_series_id"].unique()
    ids = {series_id: f"{i+start_id:06d}" for i, series_id in enumerate(unique_series)}
    df["id"] = df["original_orthanc_series_id"].map(ids).astype(str)
    return df


def format_age(age_str: str | int) -> int:
    """
    Format the age string to an integer representing the age in years.
    Args:
        age_str (str | int): The age string to format. The input age string can be in the format 'NNY' (years), 'NNM' (months), or 'NND' (days).
    Returns:
        int: The formatted age as an integer representing the age in years.
    """
    if age_str is None:
        return None
    if isinstance(age_str, int):
        return age_str
    if age_str.isdigit():
        return int(age_str)
    if age_str.endswith("Y"):
        return int(age_str[:-1])
    elif age_str.endswith("M"):
        return int(age_str[:-1]) // 12
    elif age_str.endswith("D"):
        return int(age_str[:-1]) // 365
    else:
        return None


def search_series(
    pacs: MICPACSOrigin,
    query: dict[str, str],
    requested_tags: list[str],
) -> pd.DataFrame:
    """
    Search for DICOM series in the PACS based on the given criteria and print the results.
    Args:
        query (dict): A dictionary containing the search query.
        requested_tags (list, optional): A list of tags to request from the PACS.
    """
    empty_columns = [
        "id",
        "original_orthanc_patient_id",
        "original_orthanc_study_id",
        "original_orthanc_series_id",
        "anonymized_orthanc_patient_id",
        "anonymized_orthanc_study_id",
        "anonymized_orthanc_series_id",
        *requested_tags,
    ]
    try:
        # Query the PACS for series matching the criteria
        series = pacs.query_resources("series", query, expand=True, requested_tags=requested_tags)
        if not series:
            print("No results or query failed.")
            return pd.DataFrame(columns=empty_columns)
        if len(series) == 0:
            print("No series found for the given criteria.")
            return pd.DataFrame(columns=empty_columns)
        print(f"Found {len(series)} series matching the criteria.")

        # Apply additional filters if provided
        results = []
        for series in series:
            series_id = series.get("ID")
            series_tags = series.get("RequestedTags", {})
            series_tags["PatientAge"] = format_age(series_tags.get("PatientAge"))
            orthanc_ids = get_orthanc_ids(pacs, series_id)
            result = {"id": "", **orthanc_ids, **series_tags}
            results.append(result)

        results_df = pd.DataFrame(results)

        # Assign IDs based on unique series IDs
        results_df = set_ids(results_df)
        return results_df

    except Exception as e:
        print(f"Error searching PACS with {query}: {e}")
    return pd.DataFrame(columns=empty_columns)


def control_matching_algorithm(
    targets_df: pd.DataFrame,
    controls_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Selects a subset of controls using greedy matching based on sex and age.
    Args:
        targets_df (pd.DataFrame): DataFrame containing the targets to be matched.
        controls_df (pd.DataFrame): DataFrame containing the available controls for matching.
    Returns:
        pd.DataFrame: DataFrame containing the selected matched controls.
    """

    # Create a copy to avoid modifying the original dataframe
    available_controls = controls_df.copy()

    # Keep one available-control dataframe per sex to avoid scanning controls
    # of other sexes for every target. Row order and original indices are kept.
    controls_by_sex = {
        sex: group.copy()
        for sex, group in available_controls.groupby("PatientSex", sort=False)
    }

    # List to store the indices of the selected controls
    selected_control_indices = []

    # Iterate through each target
    for _, target in targets_df.iterrows():

        target_age = target["PatientAge"]
        target_sex = target["PatientSex"]

        # Select only the remaining controls with the same sex
        same_sex_controls = controls_by_sex.get(target_sex)

        # Skip if there are no remaining controls of this sex
        if same_sex_controls is None or same_sex_controls.empty:
            continue

        # Compute absolute age difference
        age_diff = (
            same_sex_controls["PatientAge"] - target_age
        ).abs()

        # Index of the closest control by age
        best_control_idx = age_diff.idxmin()

        # Store the selected control
        selected_control_indices.append(best_control_idx)

        # Remove the selected control from its available-sex pool
        controls_by_sex[target_sex] = same_sex_controls.drop(best_control_idx)

    # Return the selected matched controls
    matched_controls = controls_df.loc[selected_control_indices].copy()
    matched_controls.reset_index(drop=True, inplace=True)
    return matched_controls


def save_dataframes(df: pd.DataFrame, dir: str, suffix: str = "") -> None:
    """
    Save the original and anonymized IDs, as well as the general info, to separate CSV files.
    Args:
        df (pd.DataFrame): The DataFrame containing the query results with original and anonymized IDs.
        dir (str): The directory where the CSV files will be saved.
        suffix (str, optional): A suffix to append to the filenames. Defaults to "".
    """
    # Original IDs dataframe
    original_ids_df = df[[
        "id",
        "original_orthanc_patient_id",
        "original_orthanc_study_id",
        "original_orthanc_series_id",
    ]]
    original_ids_file = build_output_filename(log_dir=dir, log_basename=f"ids_original{suffix}", file_type="csv")
    original_ids_df.to_csv(original_ids_file, index=False)
    # logger.info("Original IDs saved to %s", original_ids_file)

    # Anonymized IDs dataframe
    anonymized_ids_df = df[[
        "id",
        "anonymized_orthanc_patient_id",
        "anonymized_orthanc_study_id",
        "anonymized_orthanc_series_id",
    ]]
    anonymized_ids_file = build_output_filename(log_dir=dir, log_basename=f"ids_anonymized{suffix}", file_type="csv")
    anonymized_ids_df.to_csv(anonymized_ids_file, index=False)
    # logger.info("Anonymized IDs saved to %s", anonymized_ids_file)

    # General info dataframe (without orthanc IDs)
    info_cols = [c for c in df.columns if "_orthanc_" not in c]
    info_df = df[info_cols]
    info_df = info_df.drop_duplicates()
    info_file = build_output_filename(log_dir=dir, log_basename=f"info{suffix}", file_type="csv")
    info_df.to_csv(info_file, index=False)
    # logger.info("General info saved to %s", info_file)


def plot_matching_statistics(
    targets_df: pd.DataFrame,
    matched_controls_df: pd.DataFrame,
    output_path: str,
) -> None:
    """
    Plot the matching statistics for the targets and matched controls, including sex distribution and age distribution.
    Args:
        targets_df (pd.DataFrame): DataFrame containing the targets to be matched.
        matched_controls_df (pd.DataFrame): DataFrame containing the selected matched controls.
    """ 
    targets_age = targets_df["PatientAge"].astype(float)
    controls_age = matched_controls_df["PatientAge"].astype(float)

    sex_stats_text = (
        f"Targets:  {targets_df['PatientSex'].value_counts().to_dict()}\n"
        f"Controls: {matched_controls_df['PatientSex'].value_counts().to_dict()}\n"
    )

    mean_cases = targets_age.mean()
    mean_controls = controls_age.mean()
    std_cases = targets_age.std()
    std_controls = controls_age.std()
    median_cases = targets_age.median()
    median_controls = controls_age.median()
    age_stats_text = (
        f"Targets:  mean={mean_cases:.2f} | std={std_cases:.2f} | median={median_cases:.2f}\n"
        f"Controls: mean={mean_controls:.2f} | std={std_controls:.2f} | median={median_controls:.2f}\n"
    )

    fig = plt.figure(figsize=(10, 4))
    gs = fig.add_gridspec(2, 2, height_ratios=[4, 1])
    ax_sex = fig.add_subplot(gs[0, 0])
    ax_age = fig.add_subplot(gs[0, 1])
    sex_stats_ax = fig.add_subplot(gs[1, 0])
    age_stats_ax = fig.add_subplot(gs[1, 1])

    # Bar plot of sex distribution
    sex_counts = pd.DataFrame({
        "Target Study Group": targets_df["PatientSex"].value_counts(),
        "Matched Control Group": matched_controls_df["PatientSex"].value_counts(),
    }).fillna(0)

    sex_counts.plot(kind="bar", ax=ax_sex, alpha=0.5, edgecolor="black")
    ax_sex.set_title("Sex Distribution")
    ax_sex.set_xlabel("")
    ax_sex.set_ylabel("Count")
    ax_sex.legend()

    # Boxplot of age distribution
    age_df = pd.DataFrame({
        "Age": pd.concat([targets_age, controls_age], ignore_index=True),
        "Group": ["Target Study Group"] * len(targets_age) + ["Matched Control Group"] * len(controls_age),
    })
    sns.boxplot(
        data=age_df,
        x="Group",
        y="Age",
        hue="Group",
        palette={"Target Study Group": "#1f77b4", "Matched Control Group": "#ff7f0e"},
        legend=False,
        ax=ax_age,
    )
    ax_age.set_xlabel("")
    ax_age.set_ylabel("Age")
    ax_age.set_title("Age Distribution")
    for patch in ax_age.patches:
        patch.set_edgecolor('black')
        patch.set_alpha(0.5)

    # Display sex statistics text
    sex_stats_ax.axis("off")
    sex_stats_ax.text(0.5, 0.5, sex_stats_text, fontsize=10, ha="center", va="center", fontfamily="monospace")

    # Display age statistics text
    age_stats_ax.axis("off")
    age_stats_ax.text(0.5, 0.5, age_stats_text, fontsize=10, ha="center", va="center", fontfamily="monospace")

    plt.tight_layout()
    fig.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"Matching statistics saved to {output_path}")


def main() -> None:
    # Parse matching filters, optional tags, and connection settings
    parser = argparse.ArgumentParser(description="Match target studies with similar control studies from Orthanc PACS.")
    parser.add_argument("--targets-query", nargs="+", required=True, help="Target DICOM filters in TAG=VALUE format.")
    parser.add_argument("--controls-query", nargs="+", required=True, help="Control DICOM filters in TAG=VALUE format.")
    parser.add_argument("--requested-tags", nargs="+", help="Additional DICOM tags to retrieve.", default=[])
    parser.add_argument("--base-url", type=str, help="Full Orthanc root URL (overrides host/port).", default=None)
    parser.add_argument("--host", type=str, help="Orthanc host (used when --base-url is not provided).", default="localhost")
    parser.add_argument("--port", type=str, help="Orthanc port (used when --base-url is not provided).", default=None)
    parser.add_argument("--log-dir", type=str, help="Directory for logs and output files.", default="logs/control_matching")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose output with processing details.")
    args = parser.parse_args()

    # Configure shared script logging
    setup_logging(log_dir=args.log_dir, logger_name="control-matching", verbose=args.verbose)

    # Convert command-line filters into query dictionaries
    try:
        targets_query = parse_query_filters(args.targets_query)
        controls_query = parse_query_filters(args.controls_query)
    except ValueError as exc:
        logger.error(str(exc))
        return

    # Keep required tags and append any user-provided tags
    requested_tags = list(DEFAULT_REQUESTED_TAGS)
    requested_tags.extend(args.requested_tags)
    requested_tags = list(dict.fromkeys(requested_tags))
    valid_tags = set(DICOM_TAGS.values())
    invalid_tags = [tag for tag in requested_tags if tag not in valid_tags]
    if invalid_tags:
        logger.error("Unknown requested DICOM tag(s): %s", ", ".join(invalid_tags))
        return

    # Build the origin PACS URL
    if args.base_url:
        base_url = args.base_url.rstrip("/")
    elif args.port:
        base_url = f"http://{args.host}:{args.port}"
    else:
        base_url = f"http://{args.host}"

    # Load credentials from environment or prompt interactively
    args.username = os.getenv("ORTHANC_ADMIN_USERNAME", None)
    args.password = os.getenv("ORTHANC_ADMIN_PASSWORD", None)
    if not args.username or not args.password:
        args.username = input("Orthanc username: ").strip()
        args.password = getpass("Orthanc password: ")

    # Connect to origin PACS and verify connectivity
    pacs = MICPACSOrigin(
        base_url=f"{base_url}/origin", user=args.username, password=args.password
    )
    if not pacs.test_connection():
        logger.error("Aborting script because PACS connection failed")
        return

    # Log filters and retrieve target series
    logger.info("Target filters: %s", targets_query)
    logger.info("Control filters: %s", controls_query)
    logger.info("Requested tags: %s", requested_tags)

    targets_df = search_series(pacs, targets_query, requested_tags)
    if targets_df.empty:
        logger.error("No target series found matching the criteria")
        return

    # Retrieve candidate controls and exclude target patients
    control_candidates_df = search_series(pacs, controls_query, requested_tags)
    if not control_candidates_df.empty and "original_orthanc_patient_id" in control_candidates_df:
        target_patient_ids = set(targets_df["original_orthanc_patient_id"].dropna().unique())
        control_candidates_df = control_candidates_df[
            ~control_candidates_df["original_orthanc_patient_id"].isin(target_patient_ids)
        ]

    # Match controls and review cohort statistics
    matched_controls_df = control_matching_algorithm(targets_df, control_candidates_df)
    if len(matched_controls_df) < len(targets_df):
        logger.warning("Matched %d of %d target series", len(matched_controls_df), len(targets_df))

    # Save the plot and cohort CSV files under the log directory
    matched_controls_df = set_ids(matched_controls_df, start_id=len(targets_df) + 1)
    plot_path = build_output_filename(log_dir=args.log_dir, log_basename="matching-statistics", file_type="png")
    plot_matching_statistics(targets_df, matched_controls_df, plot_path)
    # save_dataframes(targets_df, dir=args.log_dir, suffix="_targets")
    # save_dataframes(matched_controls_df, dir=args.log_dir, suffix="_matched_controls")
    logger.info("Control matching finished")


if __name__ == "__main__":
    main()
