"""
================================================================
MICPACS Authorization Filter

Simple authorization using HTTP Basic Auth:
- Admin: full access to all operations
- Regular users: read-only (GET) + queries (POST /tools/find)
================================================================
"""

import os
import base64

ADMIN_USERNAME = os.getenv("ORTHANC_ADMIN_USERNAME")

def GetUsername(headers) -> str | None:
    """
    Extract username from Authorization header.
    """
    auth = headers.get('authorization', '')
    if not auth.startswith('Basic '):
        return None
    try:
        credentials = base64.b64decode(auth[6:]).decode('utf-8')
        return credentials.split(':')[0]
    except:
        return None


def AuthorizationFilter(uri: str, **request) -> bool:
    """
    Filter incoming HTTP requests.
    Returns True to allow, False to deny (HTTP 403).
    Method codes from Orthanc: 1=GET, 2=POST, 3=PUT, 4=DELETE
    """
    method = request['method']
    headers = request.get('headers', {})
    username = GetUsername(headers)

    # Operations require authentication
    if username is None:
        return False

    # Admin has full access
    if username == ADMIN_USERNAME:
        return True

    # Regular users have read-only access
    if method == 1:  # GET
        return True

    # Allow read-only queries
    if method == 2 and ('/tools/find' in uri or uri.rstrip('/') == '/micpacs/query'):  # POST
        return True

    # Deny everything else
    return False