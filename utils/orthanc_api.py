"""
================================================================
Orthanc API Helper Functions

Provides utility functions to interact with the Orthanc REST
API, including:
    - Sending GET, PUT, POST, and DELETE requests using both
the orthanc plugin API and HTTP with authentication.
    - Automatic JSON encoding of request payloads and decoding
of responses when requested.
================================================================
"""
import json
import orthanc
from typing import Any


def json_decode(content: bytes | str | dict | list) -> Any:
    """
    Decodes API content into a Python object.
    """
    if isinstance(content, (dict, list)):
        return content
    if isinstance(content, bytes):
        content = content.decode("utf-8")
    try:
        return json.loads(content)  # Attempt to decode as JSON
    except json.JSONDecodeError:
        return content  # Return decoded string if it's not valid JSON


def api_get(endpoint: str, decode_response: bool = False) -> Any:
    """
    Helper function to send GET requests to Orthanc REST API.
    Args:
        endpoint (str): The API endpoint.
        decode_response (bool, optional): Whether to decode the response, instead of returning raw bytes. If True, attempts to decode as JSON or string.
    Returns:
        Any: The response content, either as raw bytes or decoded JSON.
    """
    response = orthanc.RestApiGet(f"{endpoint}")
    if decode_response:
        return json_decode(response)
    return response


def api_put(endpoint: str, data: str = None, decode_response: bool = False) -> Any:
    """
    Helper function to send PUT requests to Orthanc REST API.
    Args:
        endpoint (str): The API endpoint.
        data (str, optional): The data to send in the request body.
        decode_response (bool, optional): Whether to decode the response, instead of returning raw bytes. If True, attempts to decode as JSON or string.
    Returns:
        Any: The response content, either as raw bytes or decoded JSON.
    """
    response = orthanc.RestApiPut(f"{endpoint}", data)
    if decode_response:
        return json_decode(response)
    return response


def api_post(endpoint: str, data: Any = None, decode_response: bool = False) -> Any:
    """
    Helper function to send POST requests to Orthanc REST API.
    Automatically encodes dict and list payloads as JSON.
    Args:
        endpoint (str): The API endpoint.
        data (Any, optional): The data to send in the request body.
        decode_response (bool, optional): Whether to decode the response, instead of returning raw bytes. If True, attempts to decode as JSON or string.
    Returns:
        Any: The response content, either as raw bytes or decoded JSON.        
    """
    if data is None:
        return orthanc.RestApiPost(f"{endpoint}")
    if isinstance(data, (dict, list)):
        payload = json.dumps(data)
    else:
        payload = data
    response = orthanc.RestApiPost(f"{endpoint}", payload)
    if decode_response:
        return json_decode(response)
    return response


def api_delete(endpoint: str, decode_response: bool = False) -> Any:
    """
    Helper function to send DELETE requests to Orthanc REST API.
    Args:
        endpoint (str): The API endpoint.
        decode_response (bool, optional): Whether to decode the response, instead of returning raw bytes. If True, attempts to decode as JSON or string.
    Returns:
        Any: The response content, either as raw bytes or decoded JSON.
    """
    response = orthanc.RestApiDelete(f"{endpoint}")
    if decode_response:
        return json_decode(response)
    return response


def http_get(orthanc_url: str, endpoint: str, username: str, password: str, decode_response: bool = False) -> Any:
    """
    Helper function to send GET requests to Orthanc REST API via HTTP.
    Args:
        orthanc_url (str): The base URL of the Orthanc instance.
        endpoint (str): The API endpoint.
        username (str): The username for authentication.
        password (str): The password for authentication.
        decode_response (bool, optional): Whether to decode the response, instead of returning raw bytes. If True, attempts to decode as JSON or string.
    Returns:
        Any: The response content, either as raw bytes or decoded JSON.
    """
    response = orthanc.HttpGet(
        f"{orthanc_url}{endpoint}",
        username,
        password
    )
    if decode_response:
        return json_decode(response)
    return response


def http_put(orthanc_url: str, endpoint: str, username: str, password: str, data: str = None, decode_response: bool = False) -> Any:
    """
    Helper function to send PUT requests to Orthanc REST API via HTTP.
    Args:
        orthanc_url (str): The base URL of the Orthanc instance.
        endpoint (str): The API endpoint.
        username (str): The username for authentication.
        password (str): The password for authentication.
        data (Any, optional): The data to send in the request body.
        decode_response (bool, optional): Whether to decode the response, instead of returning raw bytes. If True, attempts to decode as JSON or string.
    Returns:
        Any: The response content, either as raw bytes or decoded JSON.
    """
    response = orthanc.HttpPut(
        f"{orthanc_url}{endpoint}",
        data or b"",
        username,
        password
    )
    if decode_response:
        return json_decode(response)
    return response


def http_post(orthanc_url: str, endpoint: str, username: str, password: str, data: Any = None, decode_response: bool = False) -> Any:
    """
    Helper function to send POST requests to Orthanc REST API via HTTP.
    Automatically encodes dict and list payloads as JSON.
    Args:
        orthanc_url (str): The base URL of the Orthanc instance.
        endpoint (str): The API endpoint.
        username (str): The username for authentication.
        password (str): The password for authentication.
        data (Any, optional): The data to send in the request body.
        decode_response (bool, optional): Whether to decode the response, instead of returning raw bytes. If True, attempts to decode as JSON or string.
    Returns:
        Any: The response content, either as raw bytes or decoded JSON.
    """
    if data is None:
        return orthanc.HttpPost(
            f"{orthanc_url}{endpoint}",
            b"",
            username,
            password
        )
    if isinstance(data, (dict, list)):
        payload = json.dumps(data)
    else:
        payload = data
    response = orthanc.HttpPost(
        f"{orthanc_url}{endpoint}",
        payload,
        username,
        password
    )
    if decode_response:
        return json_decode(response)
    return response


def http_delete(orthanc_url: str, endpoint: str, username: str, password: str, decode_response: bool = False) -> Any:
    """
    Helper function to send DELETE requests to Orthanc REST API via HTTP.
    Args:
        orthanc_url (str): The base URL of the Orthanc instance.
        endpoint (str): The API endpoint.
        username (str): The username for authentication.
        password (str): The password for authentication.
        decode_response (bool, optional): Whether to decode the response, instead of returning raw bytes. If True, attempts to decode as JSON or string.
    Returns:
        Any: The response content, either as raw bytes or decoded JSON.
    """
    response = orthanc.HttpDelete(
        f"{orthanc_url}{endpoint}",
        username,
        password
    )
    if decode_response:
        return json_decode(response)
    return response