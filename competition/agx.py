"""Authenticated AGX client. Never follow redirects with credentials."""

import http.client
import json
import os
import subprocess
from functools import lru_cache
from pathlib import Path

CID = "6aa216ea-b537-59c3-bbf5-2f39e6f89ce5"
COMP = "/competitions/" + CID


@lru_cache(maxsize=1)
def key():
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    cmd = """
    $ErrorActionPreference='Stop'
    Add-Type -AssemblyName System.Security
    $file=Join-Path $env:LOCALAPPDATA 'HelixAgent/agx.dpapi'
    $data=[Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($file),$null,'CurrentUser')
    [Console]::OpenStandardOutput().Write($data,0,$data.Length)
    """
    return subprocess.run(
        [str(exe), "-NoProfile", "-NonInteractive", "-Command", cmd],
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=15,
        check=True,
    ).stdout.decode("ascii")


class RemoteError(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__(f"AGX HTTP {status}")


def _request(path, body=None, token=None, stream=None, direct=False):
    headers = {
        "Accept-Encoding": "gzip" if stream else "identity",
        "Authorization": "Bearer " + key(),
    }
    if token:
        headers["Idempotency-Key"] = token
    if isinstance(body, dict):
        body = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    elif body is not None:
        headers["Content-Type"] = "application/zip"
    conn = http.client.HTTPSConnection("agx.cool", timeout=75)
    try:
        conn.request(
            "GET" if body is None else "POST",
            "/api/v1" + (path if direct or path.startswith("/me/") else "/python-submissions" + path),
            body=body,
            headers=headers,
        )
        r = conn.getresponse()
        if not 200 <= r.status < 300:
            raise RemoteError(r.status)
        if stream:
            return stream(r)
        return json.loads(r.read() or b"{}")
    finally:
        conn.close()


def request(path, **opts):
    import time

    for i in range(3):
        try:
            return _request(path, **opts)
        except (OSError, http.client.HTTPException):
            if i == 2 or opts.get("body") is not None:
                raise
            time.sleep(i + 1)
