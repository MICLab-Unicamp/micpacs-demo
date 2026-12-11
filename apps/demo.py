"""Interactive Streamlit demo for series-level control matching in MICPACS."""

from __future__ import annotations

import os
import sys
from io import BytesIO
from pathlib import PurePosixPath
from typing import Any
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv

sys.path.append(os.getcwd())

from scripts.control_matching import control_matching_algorithm
from scripts.pacs import DICOM_KEYWORDS, MICPACSAnon, MICPACSOrigin

load_dotenv()

DEFAULT_TAGS = [
	"PatientSex",
	"PatientAge",
	"PatientID",
	"StudyDescription",
	"SeriesDescription",
	"Modality",
	"StudyDate",
	"SeriesInstanceUID",
]
DISPLAY_LIMIT = 100
RESULT_COLUMNS = ["Series ID", "PatientID", "PatientSex", "PatientAge", "StudyDescription", "SeriesDescription", "Modality", "StudyDate"]
DEFAULT_FILTERS = {
	"targets": [("data-origin", "rsna-pneumonia-detection-challenge"), ("StudyDescription", "Lung Opacity")],
	"controls": [("data-origin", "rsna-pneumonia-detection-challenge"), ("StudyDescription", "Normal")],
}


def format_age(age: Any) -> int | None:
	"""Convert DICOM age values (NNNY, NNNM, NNND) to whole years."""
	if age is None or pd.isna(age):
		return None
	value = str(age).strip().upper()
	try:
		if value.endswith("Y"):
			return int(value[:-1])
		if value.endswith("M"):
			return int(value[:-1]) // 12
		if value.endswith("D"):
			return int(value[:-1]) // 365
		return int(value)
	except (TypeError, ValueError):
		return None


def parse_filters(raw_filters: list[tuple[str, str]]) -> dict[str, str]:
	"""Turn the UI filter rows into the query mapping accepted by MICPACS."""
	return {
		("data_origin" if key == "data-origin" else key): value
		for key, value in raw_filters
		if key and value.strip()
	}


def query_series(pacs: MICPACSOrigin, query: dict[str, str]) -> pd.DataFrame:
	"""Query series with only the tags used by the UI and matching algorithm."""
	requested_tags = list(DEFAULT_TAGS)
	requested_tags.extend(key for key in query if key in DICOM_KEYWORDS)
	requested_tags = list(dict.fromkeys(requested_tags))
	results = pacs.query_resources(
		"series",
		query=query,
		expand=True,
		requested_tags=requested_tags,
	)
	rows = []
	for result in results:
		if not isinstance(result, dict):
			continue
		tags = result.get("RequestedTags") or result.get("MainDicomTags") or {}
		row = {
			"Series ID": result.get("ID", ""),
			"PatientID": tags.get("PatientID", ""),
			"PatientSex": tags.get("PatientSex", ""),
			"PatientAge": format_age(tags.get("PatientAge")),
			"StudyDescription": tags.get("StudyDescription", ""),
			"SeriesDescription": tags.get("SeriesDescription", ""),
			"Modality": tags.get("Modality", ""),
			"StudyDate": tags.get("StudyDate", ""),
		}
		for tag in query:
			if tag in DICOM_KEYWORDS and tag not in row:
				row[tag] = tags.get(tag, "")
		rows.append(row)
	extra_columns = [key for key in query if key in DICOM_KEYWORDS]
	columns = list(dict.fromkeys([*RESULT_COLUMNS, *extra_columns]))
	return pd.DataFrame(rows, columns=columns)


def render_query_builder(prefix: str, heading: str) -> tuple[dict[str, str], bool]:
	"""Render repeatable exact-match filters for DICOM tags or study metadata."""
	st.markdown(f"#### {heading}")
	state_key = f"{prefix}_filters"
	initialized_key = f"{prefix}_filters_initialized"
	if not st.session_state.get(initialized_key):
		if not st.session_state.get(state_key):
			st.session_state[state_key] = DEFAULT_FILTERS[prefix].copy()
		st.session_state[initialized_key] = True

	filter_type = st.selectbox(
		"Filter type",
		["DICOM tag", "Custom metadata"],
		key=f"{prefix}_filter_type",
	)
	if filter_type == "DICOM tag":
		filter_key = st.selectbox(
			"DICOM tag",
		sorted(DICOM_KEYWORDS),
			key=f"{prefix}_dicom_tag",
		)
	else:
		filter_key = st.text_input(
			"Metadata key",
			placeholder="data-origin or an attribute key (e.g. demo)",
			key=f"{prefix}_metadata_key",
		).strip()
	filter_value = st.text_input("Value", key=f"{prefix}_new_value")
	if st.button("Add filter", key=f"{prefix}_add_filter", width="stretch"):
		if filter_key and filter_value.strip():
			st.session_state[state_key] = [
				(item_key, item_value)
				for item_key, item_value in st.session_state[state_key]
				if item_key != filter_key
			]
			st.session_state[state_key].append((filter_key, filter_value.strip()))
			st.rerun()
		st.warning("Enter a filter key and value.")

	active_filters = st.session_state[state_key]
	if active_filters:
		st.caption("Active filters (combined with AND):")
		for index, (key, value) in enumerate(active_filters):
			label_col, remove_col = st.columns([5, 1])
			label_col.write(f"{key} = {value}")
			if remove_col.button("×", key=f"{prefix}_remove_{index}", help="Remove filter"):
				active_filters.pop(index)
				st.rerun()
	else:
		st.caption("Add at least one filter to search the PACS.")

	submitted = st.button(
		"Search series",
		key=f"{prefix}_search",
		type="primary",
		width="stretch",
		disabled=not active_filters,
	)
	return parse_filters(active_filters), submitted


def _select_all_series(prefix: str, all_series_ids: list[str], widget_key: str) -> None:
	"""Select or deselect every series returned by this query."""
	if st.session_state[widget_key]:
		st.session_state[f"{prefix}_selected_ids"] = all_series_ids
	else:
		st.session_state[f"{prefix}_selected_ids"] = []
	st.session_state[f"{prefix}_selection_revision"] += 1
	st.session_state.pop("matched_controls", None)
	st.session_state.pop("download_payload", None)


def page_series(prefix: str, frame: pd.DataFrame) -> pd.DataFrame:
	"""Show a bounded page and edit selection across the complete result set."""
	if frame.empty:
		st.info("No series found for this query.")
		return frame
	all_series_ids = frame["Series ID"].tolist()
	selected_ids_key = f"{prefix}_selected_ids"
	revision_key = f"{prefix}_selection_revision"
	if selected_ids_key not in st.session_state:
		st.session_state[selected_ids_key] = all_series_ids.copy()
	if revision_key not in st.session_state:
		st.session_state[revision_key] = 0

	page_count = (len(frame) - 1) // DISPLAY_LIMIT + 1
	page = st.selectbox(
		f"Results page (up to {DISPLAY_LIMIT} series per page)",
		options=list(range(1, page_count + 1)),
		format_func=lambda value: f"{value} / {page_count}",
		key=f"{prefix}_page",
	)
	page_frame = frame.iloc[(page - 1) * DISPLAY_LIMIT : page * DISPLAY_LIMIT].copy()
	selected_ids = set(st.session_state[selected_ids_key])
	all_selected = bool(all_series_ids) and set(all_series_ids).issubset(selected_ids)
	widget_key = f"{prefix}_select_all_{st.session_state[revision_key]}"
	st.checkbox(
		"Select all filtered series",
		value=all_selected,
		key=widget_key,
		on_change=_select_all_series,
		args=(prefix, all_series_ids, widget_key),
	)

	visible_columns = [column for column in page_frame.columns if column != "PatientID"]
	editable = page_frame[visible_columns].copy()
	editable.insert(0, "Selected", page_frame["Series ID"].isin(selected_ids).to_numpy())
	editor_key = f"{prefix}_series_editor_{st.session_state[revision_key]}_{page}"
	edited = st.data_editor(
		editable,
		column_config={"Selected": st.column_config.CheckboxColumn("Selected", help="Include this series")},
		disabled=[column for column in editable.columns if column != "Selected"],
		hide_index=True,
		width="stretch",
		key=editor_key,
	)
	page_ids = page_frame["Series ID"].tolist()
	page_selected_ids = edited.loc[edited["Selected"], "Series ID"].tolist()
	updated_ids = selected_ids.difference(page_ids).union(page_selected_ids)
	if updated_ids != selected_ids:
		st.session_state[selected_ids_key] = [series_id for series_id in all_series_ids if series_id in updated_ids]
		st.session_state[revision_key] += 1
		st.session_state.pop("matched_controls", None)
		st.session_state.pop("download_payload", None)
		st.rerun()

	return frame[frame["Series ID"].isin(st.session_state[selected_ids_key])]


def get_series_download_bytes(
	source: MICPACSOrigin | MICPACSAnon,
	series_id: str,
	file_format: str,
) -> bytes | None:
	"""Fetch one series archive or compressed NIfTI from the selected PACS."""
	if file_format == "DICOM (.zip)":
		return source.api_get(f"/series/{series_id}/archive")
	return source.api_get(f"/series/{series_id}/nifti?compress")


def build_matching_figures(
	targets: pd.DataFrame,
	matched_controls: pd.DataFrame,
) -> tuple[Any, Any]:
	"""Build interactive sex-count and age-distribution Plotly figures."""
	sex_data = pd.concat(
		[
			targets["PatientSex"].fillna("Not provided").replace("", "Not provided").value_counts().rename("Count").rename_axis("Sex").reset_index().assign(Group="Targets"),
			matched_controls["PatientSex"].fillna("Not provided").replace("", "Not provided").value_counts().rename("Count").rename_axis("Sex").reset_index().assign(Group="Matched controls"),
		],
		ignore_index=True,
	)
	sex_figure = px.bar(
		sex_data,
		x="Sex",
		y="Count",
		color="Group",
		barmode="group",
		opacity=0.9,
		color_discrete_map={"Targets": "#2878B5", "Matched controls": "#F28E2B"},
		labels={"Sex": "Patient sex", "Count": "Series", "Group": "Cohort"},
		title="Sex distribution",
	)
	sex_figure.update_layout(
		template="plotly_white",
		legend_title_text="",
		height=360,
		margin={"l": 20, "r": 20, "t": 55, "b": 20},
	)

	age_data = pd.concat(
		[
			pd.DataFrame({"Age": pd.to_numeric(targets["PatientAge"], errors="coerce"), "Cohort": "Targets"}),
			pd.DataFrame({"Age": pd.to_numeric(matched_controls["PatientAge"], errors="coerce"), "Cohort": "Matched controls"}),
		],
		ignore_index=True,
	).dropna(subset=["Age"])
	age_figure = px.box(
		age_data,
		x="Cohort",
		y="Age",
		color="Cohort",
		points="outliers",
		color_discrete_map={"Targets": "#2878B5", "Matched controls": "#F28E2B"},
		labels={"Cohort": "", "Age": "Age (years)"},
		title="Age distribution",
	)
	age_figure.update_layout(
		template="plotly_white",
		showlegend=False,
		height=360,
		margin={"l": 20, "r": 20, "t": 55, "b": 20},
	)
	age_figure.update_traces(hovertemplate="%{x}<br>Age: %{y} years<extra></extra>")
	return sex_figure, age_figure


def build_download_bundle(
	pacs: MICPACSOrigin,
	anon_url: str,
	username: str,
	password: str,
	groups: list[tuple[str, pd.DataFrame]],
	file_format: str,
	use_anonymized: bool,
	progress_callback: Any = None,
) -> tuple[bytes, list[str], int]:
	"""Download selected cohorts into a ZIP containing one directory per series."""
	source: MICPACSOrigin | MICPACSAnon = MICPACSAnon(anon_url, username, password) if use_anonymized else pacs
	series_entries = [
		(group_name, row)
		for group_name, frame in groups
		for _, row in frame.iterrows()
	]
	failed: list[str] = []
	succeeded = 0
	bundle_buffer = BytesIO()

	with ZipFile(bundle_buffer, mode="w", compression=ZIP_DEFLATED) as bundle:
		for index, (group_name, row) in enumerate(series_entries, start=1):
			original_id = str(row["Series ID"])
			folder = f"{group_name}/{original_id}"
			try:
				download_id = original_id
				if use_anonymized:
					mapping = pacs.get_anonymized_orthanc_ids("series", original_id) or {}
					download_id = mapping.get("series_id")
					if not download_id:
						failed.append(f"{folder}: no anonymized series mapping found")
						continue

				payload = get_series_download_bytes(source, download_id, file_format)
				if payload is None:
					if file_format == "NIfTI (.nii.gz)":
						failed.append(
							f"{folder}: NIfTI conversion failed; this series may not have regular 3D slice spacing. "
							"Try DICOM (.zip) instead."
						)
					else:
						failed.append(f"{folder}: PACS did not return a DICOM archive")
					continue

				if file_format == "DICOM (.zip)":
					try:
						with ZipFile(BytesIO(payload)) as series_archive:
							for member in series_archive.infolist():
								member_path = PurePosixPath(member.filename)
								if member.is_dir() or member_path.is_absolute() or ".." in member_path.parts:
									continue
								bundle.writestr(f"{folder}/{member_path.as_posix()}", series_archive.read(member))
					except BadZipFile:
						failed.append(f"{folder}: the PACS response was not a valid ZIP archive")
						continue
				else:
					bundle.writestr(f"{folder}/{original_id}.nii.gz", payload)
				succeeded += 1
			except Exception as exc:
				failed.append(f"{folder}: {exc}")
			finally:
				if progress_callback:
					progress_callback(index / max(len(series_entries), 1))

		if failed:
			bundle.writestr("download_report.txt", "\n".join(failed))

	return bundle_buffer.getvalue(), failed, succeeded


def add_query_results_to_state(state_key: str, query: dict[str, str], pacs: MICPACSOrigin) -> None:
	"""Execute a query and keep its results and query definition in session state."""
	st.session_state.pop("matched_controls", None)
	st.session_state.pop("download_payload", None)
	try:
		results = query_series(pacs, query)
		st.session_state[state_key] = results
		st.session_state[f"{state_key}_query"] = query
		st.session_state[f"{state_key}_error"] = None
		prefix = "targets" if state_key == "target_results" else "controls"
		st.session_state[f"{prefix}_selected_ids"] = results["Series ID"].tolist()
		st.session_state[f"{prefix}_selection_revision"] = st.session_state.get(f"{prefix}_selection_revision", 0) + 1
	except Exception as exc:
		st.session_state[state_key] = pd.DataFrame(columns=RESULT_COLUMNS)
		st.session_state[f"{state_key}_error"] = str(exc)
		prefix = "targets" if state_key == "target_results" else "controls"
		st.session_state[f"{prefix}_selected_ids"] = []
		st.session_state[f"{prefix}_selection_revision"] = st.session_state.get(f"{prefix}_selection_revision", 0) + 1


def main() -> None:
	st.set_page_config(page_title="MICPACS · Control Matching", page_icon="🗃️", layout="wide")
	st.title("🗃️ MICPACS · Control Matching")
	st.caption("Explore PACS series, build a target cohort, and find controls matched by sex and age.")


	with st.sidebar:
		st.header("PACS connection")
		origin_url = st.text_input(
			"Full Origin URL",
			value=os.getenv("MICPACS_ORIGIN_URL", "http://localhost/origin"),
			help="Include the /origin prefix, for example https://pacs.example.org/origin.",
		).strip().rstrip("/")
		anon_url = st.text_input(
			"Full Anon URL",
			value=os.getenv("MICPACS_ANON_URL", "http://localhost/anon"),
		).strip().rstrip("/")
		username = st.text_input("Username", value=os.getenv("ORTHANC_READONLY_USERNAME", ""))
		password = st.text_input(
			"Password",
			value=os.getenv("ORTHANC_READONLY_PASSWORD", ""),
			type="password",
		)
		connect = st.button("Connect to Origin", type="primary", width="stretch")

	if connect:
		if not origin_url or not username or not password:
			st.sidebar.error("Enter a URL, username, and password.")
		else:
			candidate = MICPACSOrigin(origin_url, username, password)
			if candidate.test_connection():
				st.session_state["origin_pacs"] = candidate
				st.session_state["anon_url"] = anon_url
				st.session_state["username"] = username
				st.session_state["password"] = password
				st.sidebar.success("Connected to Origin.")
			else:
				st.sidebar.error("Connection failed. Check the URL, credentials, and network access.")

	pacs = st.session_state.get("origin_pacs")
	if pacs is None:
		st.warning("Configure the connection in the sidebar to get started.")
		st.markdown(
			"Streamlit runs outside the containers and makes server-side HTTP requests to the MICPACS API. "
			"The host running this app must be able to reach the Origin/Anon endpoints exposed by Nginx."
		)
		return

	target_col, control_col = st.columns(2, gap="large")
	with target_col:
		st.subheader("1 · Select target series")
		target_query, target_search = render_query_builder("targets", "Filter target series")
		if target_search:
			add_query_results_to_state("target_results", target_query, pacs)
		target_results = st.session_state.get("target_results", pd.DataFrame(columns=RESULT_COLUMNS))
		if st.session_state.get("target_results_error"):
			st.error(f"Query failed: {st.session_state['target_results_error']}")
		if not target_results.empty:
			st.metric("Target series returned", f"{len(target_results):,}")
			page_series("targets", target_results)
			target_ids = st.session_state.get("targets_selected_ids", target_results["Series ID"].tolist())
			targets = target_results[target_results["Series ID"].isin(target_ids)].copy()
			st.caption(f"{len(targets):,} of {len(target_results):,} target series selected.")
		else:
			targets = pd.DataFrame(columns=RESULT_COLUMNS)

	with control_col:
		st.subheader("2 · Select control candidates")
		control_query, control_search = render_query_builder("controls", "Filter control candidates")
		if control_search:
			add_query_results_to_state("control_results", control_query, pacs)
		control_results = st.session_state.get("control_results", pd.DataFrame(columns=RESULT_COLUMNS))
		if st.session_state.get("control_results_error"):
			st.error(f"Query failed: {st.session_state['control_results_error']}")
		if not control_results.empty:
			st.metric("Control candidates found", f"{len(control_results):,}")
			page_series("controls", control_results)
			control_ids = st.session_state.get("controls_selected_ids", control_results["Series ID"].tolist())
			selected_candidates = control_results[control_results["Series ID"].isin(control_ids)].copy()
			st.caption(f"{len(selected_candidates):,} of {len(control_results):,} control candidates selected.")
		else:
			selected_candidates = pd.DataFrame(columns=RESULT_COLUMNS)

	st.divider()
	st.subheader("3 · Match controls")
	can_match = not targets.empty and not selected_candidates.empty
	if not can_match:
		st.caption("Select at least one target series and at least one control candidate to enable matching.")
	if st.button("Find matched controls", type="primary", width="stretch", disabled=not can_match):
		candidates = selected_candidates.copy()
		target_patient_ids = set(targets["PatientID"].dropna().astype(str)) - {""}
		candidates = candidates[~candidates["PatientID"].astype(str).isin(target_patient_ids)]
		with st.spinner("Matching target series to the closest available controls by sex and age…"):
			st.session_state["matched_controls"] = control_matching_algorithm(targets, candidates)
		st.session_state.pop("download_payload", None)

	matched = st.session_state.get("matched_controls")
	if matched is not None:
		st.subheader("4 · Matching results")
		metric_cols = st.columns(3)
		metric_cols[0].metric("Targets", len(targets))
		metric_cols[1].metric("Matched controls", len(matched))
		metric_cols[2].metric("Unmatched targets", max(len(targets) - len(matched), 0))
		if len(matched) < len(targets):
			st.warning("Some targets could not be matched. Check available ages/sexes and the candidate filters.")
		if targets["PatientAge"].isna().any() or targets["PatientSex"].fillna("").eq("").any():
			st.warning("Targets without age or sex are excluded from matching.")
		st.dataframe(matched.drop(columns=["PatientID"]), hide_index=True, width="stretch")

		if not matched.empty:
			stats_col, ages_col = st.columns(2)
			sex_figure, age_figure = build_matching_figures(targets, matched)
			with stats_col:
				st.plotly_chart(sex_figure, width="stretch", config={"displaylogo": False})
			with ages_col:
				if age_figure.data:
					st.plotly_chart(age_figure, width="stretch", config={"displaylogo": False})
				else:
					st.info("No valid age values are available to plot.")
				for label, frame in (("Targets", targets), ("Controls", matched)):
					age = pd.to_numeric(frame["PatientAge"], errors="coerce")
					st.caption(f"{label}: mean {age.mean():.1f} · standard deviation {age.std():.1f} · median {age.median():.1f} years")
		else:
			st.info("No eligible controls were found for the selected targets.")

		st.subheader("5 · Download series")
		available_download_groups = ["Targets"]
		if not matched.empty:
			available_download_groups.extend(["Matched controls", "Both cohorts"])
		download_group = st.selectbox("Cohort to download", available_download_groups, key="download_cohort")
		if download_group == "Targets":
			download_groups = [("targets", targets)]
		elif download_group == "Matched controls":
			download_groups = [("matched_controls", matched)]
		else:
			download_groups = [("targets", targets), ("matched_controls", matched)]

		source_choice = st.radio(
			"Data repository",
			["Anonymized (recommended)", "Original"],
			horizontal=True,
		)
		if source_choice == "Anonymized (recommended)" and not st.session_state.get("anon_url", "").strip():
			st.warning("Enter the Anon PACS URL in the connection settings before downloading anonymized series.")
		file_format = st.radio("Format", ["DICOM (.zip)", "NIfTI (.nii.gz)"], horizontal=True)
		series_count = sum(len(frame) for _, frame in download_groups)
		download_signature = (
			download_group,
			source_choice,
			file_format,
			tuple((group, tuple(frame["Series ID"].astype(str))) for group, frame in download_groups),
		)
		st.caption(
			f"The download will contain {series_count:,} series in separate folders inside one ZIP archive. "
			"Large cohorts may require substantial memory and download time."
		)
		if file_format == "NIfTI (.nii.gz)":
			st.info(
				"NIfTI conversion requires suitable 3D slice geometry. Some series (including single-image or "
				"irregularly spaced series) may not convert; those will be listed in the download report."
			)

		if st.button(
			"Prepare cohort download",
			key="prepare_download",
			disabled=series_count == 0 or (
				source_choice == "Anonymized (recommended)"
				and not st.session_state.get("anon_url", "").strip()
			),
		):
			st.session_state.pop("download_payload", None)
			progress = st.progress(0.0, text="Preparing series bundle…")
			try:
				bundle, failures, succeeded = build_download_bundle(
					pacs=pacs,
					anon_url=st.session_state.get("anon_url", "").rstrip("/"),
					username=st.session_state["username"],
					password=st.session_state["password"],
					groups=download_groups,
					file_format=file_format,
					use_anonymized=source_choice == "Anonymized (recommended)",
					progress_callback=lambda value: progress.progress(value, text=f"Downloaded {value:.0%} of series…"),
				)
			except Exception as exc:
				st.error(f"Download preparation failed: {exc}")
			else:
				st.session_state["download_payload"] = bundle
				st.session_state["download_name"] = f"micpacs-{download_group.lower().replace(' ', '-')}.zip"
				st.session_state["download_signature"] = download_signature
				if failures:
					st.warning(f"Downloaded {succeeded:,} series; {len(failures):,} could not be included. See download_report.txt in the archive.")
				else:
					st.success(f"Successfully prepared {succeeded:,} series.")
			finally:
				progress.empty()

		if (
			st.session_state.get("download_payload") is not None
			and st.session_state.get("download_signature") == download_signature
		):
			st.download_button(
				"Download ZIP bundle",
				data=st.session_state["download_payload"],
				file_name=st.session_state["download_name"],
				mime="application/zip",
				width="stretch",
			)

	st.divider()
	st.caption(
		"Greedy 1:1 series matching: same sex and smallest absolute age difference. "
		"Series belonging to target patients are excluded when PatientID is available. Demonstration use only; not for clinical use."
	)


if __name__ == "__main__":
	main()
