import os
import requests
from typing import Any
from urllib.parse import quote

import logging
logger = logging.getLogger(__name__)

# DICOM TAGS
from pydicom.datadict import DicomDictionary
from pydicom.datadict import add_dict_entries

# Add new DICOM tags to the dictionary
new_entries = { # (VR, VM, Name, Retired, Keyword)
    0x00100041: ("SQ", "1", "Gender Identity Sequence", "", "GenderIdentitySequence"),
    0x00100044: ("SQ", "1", "Gender Identity Code Sequence", "", "GenderIdentityCodeSequence"),
}
add_dict_entries(new_entries)

DICOM_TAGS = {}

for tag, value in DicomDictionary.items():
    hex_tag = f"{tag >> 16:04X},{tag & 0xFFFF:04X}"
    tag_name = value[4]  # keyword

    DICOM_TAGS[hex_tag] = tag_name

DICOM_KEYWORDS = {tag_name for tag_name in DICOM_TAGS.values() if tag_name}


# ============================================================
# ==================== Base MICPACS class ====================
# ============================================================


class MICPACS:
    """
    A class to manage interactions with the Orthanc REST API.
    """
    def __init__(self, base_url: str, user: str, password: str) -> None:
        """
        Initializes the connection session.
        Args:
            base_url (str): The Orthanc server URL.
            user (str, optional): Orthanc username.
            password (str, optional): Orthanc password.
        """
        self.base_url = base_url.rstrip('/')
        self.user = user
        self.password = password
        self.session = requests.Session()
        self.session.auth = (self.user, self.password)
        self.resource_types = ["patients", "studies", "series", "instances"]


    def api_get(self, endpoint: str, decode_response: bool = False, **kwargs) -> Any:
        """
        Helper method to perform a GET request to the Orthanc API.
        Args:
            endpoint (str): The API endpoint (e.g., '/studies').
            decode_response (bool): Whether to decode the response as JSON.
            **kwargs: Extra arguments forwarded to requests.Session.get()
                      (e.g., params, headers, timeout).
        Returns:
            Any: The response content, either as raw bytes or decoded object (dict, list, etc.). Returns None if the request failed.
        """
        try:
            response = self.session.get(f"{self.base_url}{endpoint}", **kwargs)
            if not response.ok:
                logger.error("GET request to %s failed with status code %s: %s", endpoint, response.status_code, response.text)
                return None
            if decode_response:
                return response.json()
            return response.content
        except Exception as exc:
            logger.exception("Error occurred while fetching API endpoint: %s, error: %s", endpoint, exc)
            return None


    def api_put(self, endpoint: str, decode_response: bool = False, **kwargs) -> Any:
        """
        Helper method to perform a PUT request to the Orthanc API.
        Args:
            endpoint (str): The API endpoint (e.g., '/studies/{id}/metadata').
            decode_response (bool): Whether to decode the response as JSON.
            **kwargs: Extra arguments forwarded to requests.Session.put()
                      (e.g., data, json, params, headers, timeout).
        Returns:
            Any: The response content, either as raw bytes or decoded object (dict, list, etc.). Returns None if the request failed.
        """
        try:
            response = self.session.put(f"{self.base_url}{endpoint}", **kwargs)
            if not response.ok:
                logger.error("PUT request to %s failed with status code %s: %s", endpoint, response.status_code, response.text)
                return None
            if decode_response:
                return response.json()
            return response.content
        except Exception as exc:
            logger.exception("Error occurred while fetching API endpoint: %s, error: %s", endpoint, exc)
            return None


    def api_post(self, endpoint: str, decode_response: bool = False, **kwargs) -> Any:
        """
        Helper method to perform a POST request to the Orthanc API.
        Args:
            endpoint (str): The API endpoint (e.g., '/tools/find').
            decode_response (bool): Whether to decode the response as JSON.
            **kwargs: Extra arguments forwarded to requests.Session.post()
                      (e.g., data, json, params, headers, timeout).
        Returns:
            Any: The response content, either as raw bytes or decoded object (dict, list, etc.). Returns None if the request failed.
        """
        try:
            response = self.session.post(f"{self.base_url}{endpoint}", **kwargs)
            if not response.ok:
                logger.error("POST request to %s failed with status code %s: %s", endpoint, response.status_code, response.text)
                return None
            if decode_response:
                return response.json()
            return response.content
        except Exception as exc:
            logger.exception("Error occurred while fetching API endpoint: %s, error: %s", endpoint, exc)
            return None


    def api_delete(self, endpoint: str, decode_response: bool = False, **kwargs) -> Any:
        """
        Helper method to perform a DELETE request to the Orthanc API.
        Args:
            endpoint (str): The API endpoint (e.g., '/studies/{id}').
            decode_response (bool): Whether to decode the response as JSON.
            **kwargs: Extra arguments forwarded to requests.Session.delete()
                      (e.g., params, headers, timeout).
        Returns:
            Any: The response content, either as raw bytes or decoded object (dict, list, etc.). Returns None if the request failed.
        """
        try:
            response = self.session.delete(f"{self.base_url}{endpoint}", **kwargs)
            if not response.ok:
                logger.error("DELETE request to %s failed with status code %s: %s", endpoint, response.status_code, response.text)
                return None
            if decode_response:
                return response.json()
            return response.content
        except Exception as exc:
            logger.exception("Error occurred while fetching API endpoint: %s, error: %s", endpoint, exc)
            return None


    def test_connection(self) -> bool:
        """
        Tests the connection to the Orthanc server.
        """
        try:
            response = self.api_get("/system", decode_response=True)
            if response is None:
                logger.error("Connection test failed: No response from server")
                return False
            return True
        except Exception as exc:
            logger.exception("Connection test failed, error: %s", exc)
            return False


    def list_resources(self, resource_type: str, expand: bool = False) -> list:
        """
        Lists all identifiers for a given resource type.
        Args:
            resource_type (str): Type of resource ('patients', 'studies', 'series', 'instances').
            expand (bool): Whether to expand the resources to include their details.
        Returns:
            list: List of resource IDs.
        """
        if expand:
            url = f"/{resource_type}?expand"
        else:
            url = f"/{resource_type}"
        try:
            return self.api_get(url, decode_response=True)
        except Exception as exc:
            logger.exception("Error listing %s, error: %s", resource_type, exc)
            return []


    def get_main_dicom_tags(self, instance_id: str) -> dict:
        """
        Retrieves the main DICOM tags for a specific instance.
        Args:
            instance_id (str): The Orthanc identifier for the instance.
        Returns:
            dict: A dictionary containing the main DICOM tags.
        """
        try:
            return self.api_get(f"/instances/{instance_id}/simplified-tags", decode_response=True)
        except Exception as exc:
            logger.exception("Error retrieving DICOM tags for instance %s, error: %s", instance_id, exc)
            return {}


    def upload_instance(self, data: bytes) -> dict:
        """
        Uploads a single DICOM file to Orthanc.
        Args:
            data (bytes): The DICOM file data.
        Returns:
            dict: JSON response from Orthanc if successful, None otherwise.
        """
        url = f"/instances"
        try:
            return self.api_post(url, data=data, decode_response=True)
        except Exception as exc:
            logger.exception("Error uploading instance, error: %s", exc)
            return None


    def query_resources(self,
        resource_type: str,
        query: dict | None = None,
        labels: list | None = None,
        constraint: str = "All",
        expand: bool = False,
        requested_tags: list | None = None
    ) -> list:
        """
        Queries resources by DICOM tags and/or study metadata.
        Args:
            resource_type (str): Type of resource ('patients', 'studies', 'series', 'instances').
            query (dict, optional): A dictionary where DICOM tags are recognized
                using DICOM_TAGS, `data_origin` filters the metadata column of that
                name, and other keys filter study_metadata.attributes.
            labels (list, optional): List of labels to filter the search. Default is None.
            constraint (str, optional): 'All' to match all labels, 'Any' to match any label. 'None' to match no labels. Default is 'All'.
            expand (bool, optional): Whether to expand the results to include resource details. Default is False.
            requested_tags (list, optional): List of DICOM tags to include in the response when expand is True (e.g., ['PatientID', 'StudyDate']).
        Returns:
            list: List of resource IDs matching the criteria.
        """
        query = {} if query is None else query
        if not isinstance(query, dict):
            raise TypeError("query must be a dictionary")

        dicom_query = {}
        metadata_query = {}
        metadata_attributes = {}
        for key, value in query.items():
            if not isinstance(key, str):
                raise TypeError("query keys must be strings")
            if key == "data_origin":
                if not isinstance(value, str):
                    raise TypeError("data_origin must be a string")
                metadata_query["data_origin"] = value
            elif key in DICOM_TAGS or key in DICOM_KEYWORDS:
                dicom_query[key] = value
            else:
                metadata_attributes[key] = value
        if metadata_attributes:
            metadata_query["attributes"] = metadata_attributes

        payload = {"Level": resource_type, "Query": dicom_query}
        if labels:
            payload["Labels"] = labels
            payload["LabelsConstraint"] = constraint
        if expand:
            payload["Expand"] = True
        if requested_tags:
            payload["Expand"] = True
            payload["RequestedTags"] = requested_tags
        try:
            if metadata_query:
                payload["StudyMetadata"] = metadata_query
                response = self.api_post("/micpacs/query", json=payload, decode_response=True)
            else:
                response = self.api_post("/tools/find", json=payload, decode_response=True)
            return response if isinstance(response, list) else []
        except Exception as exc:
            logger.exception("Error querying %s, error: %s", resource_type, exc)
            return []


    def delete_resource(self, resource_type: str, resource_id: str) -> bool:
        """
        Deletes a resource from Orthanc by its internal ID.
        Args:
            resource_type (str): Type of resource ('patients', 'studies', 'series', 'instances').
            resource_id (str): The Orthanc identifier for the resource.
        Returns:
            bool: True if the resource was deleted successfully, False otherwise.
        """

        url = f"/{resource_type}/{resource_id}"
        try:
            self.api_delete(url)
            return True
        except Exception as exc:
            logger.exception("Error deleting %s from %s, error: %s", resource_id, resource_type, exc)
            return False


    def download_instance(self, instance_id: str, output_dir: str) -> bool | str:
        """
        Downloads a DICOM file from Orthanc by instance ID.
        Args:
            instance_id (str): The Orthanc instance ID.
            output_dir (str): Directory where to save the DICOM file.
        Returns:
            bool | str: The file path if the download was successful, False otherwise.

        """
        url = f"/instances/{instance_id}/file"
        try:
            response = self.api_get(url)
            if response is None:
                logger.error("No response when downloading instance %s", instance_id)
                return False
            file_path = os.path.join(output_dir, f"{instance_id}.dcm")
            os.makedirs(output_dir, exist_ok=True)
            with open(file_path, "wb") as f:
                f.write(response)
            return file_path
        except Exception as exc:
            logger.exception("Error downloading instance %s, error: %s", instance_id, exc)
            return False


    def download_resource(self, resource_type: str, resource_id: str, output_dir: str) -> bool | str:
        """
        Downloads all instances for a given resource type.
        Args:
            resource_type (str): The Orthanc resource type ('patients', 'studies', 'series', 'instances').
            resource_id (str): The Orthanc resource ID.
            output_dir (str): Directory where to save the DICOM files.
        Returns:
            bool | str: The file path if the download was successful, False otherwise.
        """
        if resource_type == "instances":
            return self.download_instance(resource_id, output_dir)

        url = f"/{resource_type}/{resource_id}/archive"
        try:
            response = self.api_get(url)
            if response is None:
                logger.error("No response when downloading %s from %s", resource_id, resource_type)
                return False
            file_path = os.path.join(output_dir, f"{resource_id}.zip")
            os.makedirs(output_dir, exist_ok=True)
            with open(file_path, "wb") as f:
                f.write(response)
            return file_path
        except Exception as exc:
            logger.exception("Error downloading %s from %s, error: %s", resource_id, resource_type, exc)
            return False


    def download_nifti(self, resource_type: str, resource_id: str, output_dir: str, compress: bool = False) -> bool | str:
        """
        Downloads a NIfTI file for a given resource type.
        Args:
            resource_type (str): The Orthanc resource type ('patients', 'studies', 'series', 'instances').
            resource_id (str): The Orthanc resource ID.
            output_dir (str): Directory where to save the NIfTI file.
            compress (bool): Whether to download a compressed NIfTI file (.nii.gz). Default is False.
        Returns:
            bool | str: The file path if the download was successful, False otherwise.
        """
        if resource_type not in ["studies", "series"]:
            logger.error("NIfTI download is only supported for 'studies' or 'series', not '%s'", resource_type)
            return False

        url = f"/{resource_type}/{resource_id}/nifti"
        if compress:
            url += "?compress"

        try:
            response = self.api_get(url)
            if response is None:
                logger.error("No response when downloading NIfTI for %s from %s", resource_id, resource_type)
                return False
            file_extension = ".nii.gz" if compress else ".nii"
            file_path = os.path.join(output_dir, f"{resource_id}{file_extension}")
            os.makedirs(output_dir, exist_ok=True)
            with open(file_path, "wb") as f:
                f.write(response)
            return file_path
        except Exception as exc:
            logger.exception("Error downloading NIfTI for %s from %s, error: %s", resource_id, resource_type, exc)
            return False


    def set_metadata(self, resource_type: str, resource_id: str, metadata_id: str, value: str) -> bool:
        """
        Sets a metadata field for a specific resource.
        Args:
            resource_type (str): 'patients', 'studies', 'series', or 'instances'.
            resource_id (str): The ID of the resource.
            metadata_id (str): The ID of the metadata field to set.
            value (str): The value to set.
        Returns:
            bool: True if the metadata was set successfully, False otherwise.
        """
        url = f"/{resource_type}/{resource_id}/metadata/{metadata_id}"
        try:
            self.api_put(url, data=value)
            return True
        except Exception as exc:
            logger.exception("Error setting metadata %s for %s %s, error: %s", metadata_id, resource_type, resource_id, exc)
            return False


    def add_label(self, resource_type: str, resource_id: str, label: str) -> bool:
        """
        Applies a label to a specific resource.
        Args:
            resource_type (str): Type of resource ('patients', 'studies', 'series', 'instances').
            resource_id (str): The Orthanc identifier for the resource.
            label (str): The label to apply.
        Returns:
            bool: True if the label was applied successfully, False otherwise.
        """
        clean_label = label.replace(" ", "_").strip()
        url = f"/{resource_type}/{resource_id}/labels/{clean_label}"
        try:
            self.api_put(url)
            return True
        except Exception as exc:
            logger.exception("Error applying label %s to %s %s, error: %s", clean_label, resource_type, resource_id, exc)
            return False


    def get_original_tags(self, instance_id: str) -> dict:
        """
        Retrieves the original DICOM tags for a specific instance.
        For the base MICPACS class, we assume the tags are not modified, so we return the main tags.
        Args:
            instance_id (str): The Orthanc identifier for the instance.
        Returns:
            dict: A dictionary containing the original DICOM tags.
        """
        return self.get_main_dicom_tags(instance_id)


    def get_parents_ids(self, resource_type: str, resource_id: str) -> dict:
        """
        Retrieves the parent IDs for a given resource.
        Args:
            resource_type (str): The Orthanc resource type ('patients', 'studies', 'series', 'instances').
            resource_id (str): The Orthanc resource ID.
        Returns:
            dict: A dictionary containing the parent IDs (e.g., for a series, returns {'series_id': '...', 'study_id': '...', 'patient_id': '...'}).
        """
        url = f"/micpacs/{resource_type}/{resource_id}/parents-ids"
        try:
            return self.api_get(url, decode_response=True)
        except Exception as exc:
            logger.exception("Error retrieving parent IDs for %s %s, error: %s", resource_type, resource_id, exc)
            return {}


# ============================================================
# =================== Origin PACS subclass ===================
# ============================================================


class MICPACSOrigin(MICPACS):
    """
    A subclass of MICPACS that includes methods specific to the origin Orthanc instance.
    """
    def __init__(self, base_url: str, user: str, password: str) -> None:
        super().__init__(base_url, user, password)


    def upload_instance(self, data: bytes, upload_path: str | None = None) -> dict:
        """
        Overrides the upload_instance method to call the origin plugin route for uploading.
        Args:
            data (bytes): The DICOM file data.
            upload_path (str | None): Original file path to sync into micpacs-db.
        Returns:
            dict: JSON response from Orthanc if successful, None otherwise.
        """
        url = "/micpacs/instances/upload"
        try:
            if upload_path is not None:
                # Quote the upload path to ensure it is safely transmitted in the header
                headers = {"upload-path": quote(upload_path, safe="")}
            else:
                headers = None

            return self.api_post(url, data=data, headers=headers, decode_response=True)
        except Exception as exc:
            logger.exception("Error uploading instance to origin plugin route, error: %s", exc)
            return None


    def update_study_metadata_in_micpacs_db(
        self,
        study_id: str,
        data_origin: str | None = None,
        attributes: dict | None = None,
    ) -> bool:
        """
        Calls the origin plugin route that updates study metadata directly in micpacs-db.
        Args:
            study_id (str): Orthanc study ID.
            data_origin (str | None): Metadata source identifier.
            attributes (dict | None): Additional metadata attributes to merge.
        Returns:
            bool: True if updated successfully, False otherwise.
        """
        url = f"/micpacs/studies/{study_id}/update-metadata"
        payload = {
            "data_origin": data_origin,
            "attributes": attributes,
        }
        try:
            response = self.api_put(url, json=payload, decode_response=True)
            if not isinstance(response, dict):
                logger.error("Failed to update metadata for study %s: invalid response", study_id)
                return False
            return bool(response.get("ok"))
        except Exception as exc:
            logger.exception("Error updating metadata in micpacs-db for study %s, error: %s", study_id, exc)
            return False


    def anonymize_and_forward_instance(self, instance_id: str, force: bool = False) -> bool:
        """
        Calls the origin plugin route that anonymizes and forwards one instance to anon Orthanc.
        Args:
            instance_id (str): Orthanc instance ID in origin.
            force (bool): Whether to force forwarding even if already forwarded.
        Returns:
            bool: True if forwarded successfully, False otherwise.
        """
        url = f"/micpacs/instances/{instance_id}/anonymize-and-forward"
        if force:
            headers = {"force": "true"}
        else:
            headers = None
        try:
            response = self.api_put(url, json={}, headers=headers, decode_response=True)
            if not isinstance(response, dict):
                logger.error("Forwarding failed for instance %s: invalid response", instance_id)
                return False
            return bool(response.get("ok"))
        except Exception as exc:
            logger.exception("Error forwarding instance %s, error: %s", instance_id, exc)
            return False


    def get_anonymized_orthanc_ids(self, resource_type: str, orthanc_id: str) -> dict | None:
        """
        Calls the origin plugin route to retrieve the anonymized Orthanc ID for a given original ID.
        Args:
            resource_type (str): The resource type ('patients', 'studies', 'series', 'instances').
            orthanc_id (str): The original Orthanc ID.
        Returns:
            dict | None: A dictionary containing the anonymized Orthanc ID(s) if found, None otherwise.
        """
        url = f"/micpacs/{resource_type}/{orthanc_id}/anonymized-ids"
        try:
            response = self.api_get(url, decode_response=True)
            if not isinstance(response, dict):
                logger.error("Failed to retrieve anonymized ID for %s %s: invalid response", resource_type, orthanc_id)
                return None
            return response
        except Exception as exc:
            logger.exception("Error retrieving anonymized ID for %s %s, error: %s", resource_type, orthanc_id, exc)
            return None


# ============================================================
# ==================== Anon PACS subclass ====================
# ============================================================


class MICPACSAnon(MICPACS):
    """
    A subclass of MICPACS that includes methods specific to the anonymization Orthanc instance.
    """
    def __init__(self, base_url: str, user: str, password: str) -> None:
        super().__init__(base_url, user, password)


    def get_original_tags(self, instance_id: str) -> dict:
        """
        Overrides the get_original_tags method to call the anon plugin route for retrieving original tags.
        Calls the anon plugin route to retrieve the original DICOM tags for an anonymized instance.
        Args:
            instance_id (str): The anonymized instance ID in orthanc-anon.
        Returns:
            dict: The original DICOM tags if successful, empty dict otherwise.
        """
        url = f"/micpacs/instances/{instance_id}/original-tags"
        try:
            response = self.api_get(url, decode_response=True)
            if not isinstance(response, dict):
                logger.error("Failed to retrieve original tags for instance %s: invalid response", instance_id)
                return {}
            return response
        except Exception as exc:
            logger.exception("Error retrieving original tags for instance %s, error: %s", instance_id, exc)
            return {}


    def get_original_orthanc_ids(self, resource_type: str, orthanc_id: str) -> dict | None:
        """
        Calls the anon plugin route to retrieve the original Orthanc ID for a given anonymized ID.
        Args:
            resource_type (str): The resource type ('patients', 'studies', 'series', 'instances').
            orthanc_id (str): The anonymized Orthanc ID.
        Returns:
            dict | None: A dictionary containing the original Orthanc ID(s) if found, None otherwise.
        """
        url = f"/micpacs/{resource_type}/{orthanc_id}/original-ids"
        try:
            response = self.api_get(url, decode_response=True)
            if not isinstance(response, dict):
                logger.error("Failed to retrieve original ID for %s %s: invalid response", resource_type, orthanc_id)
                return None
            return response
        except Exception as exc:
            logger.exception("Error retrieving original ID for %s %s, error: %s", resource_type, orthanc_id, exc)
            return None