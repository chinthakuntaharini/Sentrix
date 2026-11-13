"""
AWS Lambda Function URL & API Gateway WSGI Adapter for Sentrix Flask PWA
Allows running the full Flask web application on AWS Lambda with zero external dependencies.
"""

import sys
import os
import io
import base64
import urllib.parse

# Ensure app root is on path
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

from web.app import app


def handler(event, context):
    """
    AWS Lambda handler converting Lambda Function URL (v2 payload) / API Gateway v1/v2
    events into standard WSGI requests and returning the Flask response.
    """
    # 1. Detect Payload Version
    is_v2 = (event.get("version") == "2.0") or ("requestContext" in event and "http" in event["requestContext"])

    if is_v2:
        http_ctx = event.get("requestContext", {}).get("http", {})
        method = http_ctx.get("method", "GET")
        path = event.get("rawPath", "/")
        query_string = event.get("rawQueryString", "")
    else:
        method = event.get("httpMethod", "GET")
        path = event.get("path", "/")
        query_string = urllib.parse.urlencode(event.get("queryStringParameters") or {})

    # 2. Extract Body
    body_str = event.get("body", "") or ""
    if event.get("isBase64Encoded", False):
        body_bytes = base64.b64decode(body_str)
    else:
        body_bytes = body_str.encode("utf-8")

    # 3. Extract Headers
    headers = event.get("headers", {}) or {}
    environ = {
        "REQUEST_METHOD": method,
        "SCRIPT_NAME": "",
        "PATH_INFO": path,
        "QUERY_STRING": query_string,
        "SERVER_NAME": "lambda.local",
        "SERVER_PORT": "443",
        "SERVER_PROTOCOL": "HTTP/1.1",
        "wsgi.version": (1, 0),
        "wsgi.url_scheme": "https",
        "wsgi.input": io.BytesIO(body_bytes),
        "wsgi.errors": sys.stderr,
        "wsgi.multithread": False,
        "wsgi.multiprocess": False,
        "wsgi.run_once": False,
        "CONTENT_LENGTH": str(len(body_bytes)),
    }

    for k, v in headers.items():
        key = k.upper().replace("-", "_")
        if key == "CONTENT_TYPE":
            environ["CONTENT_TYPE"] = v
        elif key == "CONTENT_LENGTH":
            environ["CONTENT_LENGTH"] = v
        else:
            environ[f"HTTP_{key}"] = v

    # Payload v2 (Function URL / HTTP API) delivers cookies in their own list, not as a header.
    # Without this the dashboard's sign-in session would never reach Flask.
    cookies = event.get("cookies")
    if cookies and "HTTP_COOKIE" not in environ:
        environ["HTTP_COOKIE"] = "; ".join(cookies)

    # 4. Invoke Flask WSGI App
    try:
        response_status = ["200 OK"]
        response_headers = []

        def start_response(status, headers, exc_info=None):
            response_status[0] = status
            response_headers.extend(headers)

        response_iter = app.wsgi_app(environ, start_response)
        response_body = b"".join(response_iter)

        status_code = int(response_status[0].split()[0])
        
        # 5. Format Response
        resp_headers_dict = {}
        cookies_list = []
        for k, v in response_headers:
            if k.lower() == "set-cookie":
                cookies_list.append(v)
            resp_headers_dict[k] = v

        # Binary check (images/icons)
        content_type = resp_headers_dict.get("Content-Type", "")
        is_binary = any(t in content_type for t in ["image/", "font/", "octet-stream", "zip", "pdf"])

        ret = {
            "statusCode": status_code,
            "headers": resp_headers_dict,
            "body": base64.b64encode(response_body).decode("utf-8") if is_binary else response_body.decode("utf-8", errors="replace"),
            "isBase64Encoded": is_binary
        }
        if cookies_list:
            ret["cookies"] = cookies_list
        return ret
    except Exception as exc:
        import traceback
        traceback.print_exc()
        return {
            "statusCode": 500,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"error": "Internal Server Error", "details": str(exc)}),
            "isBase64Encoded": False
        }
