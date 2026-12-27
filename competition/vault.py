"""Windows user-bound credential reader for the Helix agent development backend."""

import os
import subprocess
from pathlib import Path


def path():
    return Path(os.environ["LOCALAPPDATA"]) / "HelixAgent" / "openai.dpapi"


def credential():
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    code = """
    $ErrorActionPreference='Stop'
    Add-Type -AssemblyName System.Security
    $file=Join-Path $env:LOCALAPPDATA 'HelixAgent/openai.dpapi'
    $plain=[Security.Cryptography.ProtectedData]::Unprotect(
        [IO.File]::ReadAllBytes($file),$null,[Security.Cryptography.DataProtectionScope]::CurrentUser)
    [Console]::OpenStandardOutput().Write($plain,0,$plain.Length)
    """
    proc = subprocess.run(
        [str(exe), "-NoProfile", "-NonInteractive", "-Command", code],
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
        timeout=15,
    )
    if proc.returncode or not proc.stdout.startswith(b"sk-"):
        raise RuntimeError("Unable to open Helix agent credentials")
    return proc.stdout.decode("ascii")


def request(route, body=None):
    import http.client
    import json

    if route not in ("/v1/models", "/v1/responses"):
        raise ValueError("Unsupported endpoint")
    conn = http.client.HTTPSConnection("api.openai.com", timeout=240)
    try:
        conn.request(
            "GET" if body is None else "POST",
            route,
            body=None if body is None else json.dumps(body),
            headers={"Authorization": "Bearer " + credential(), "Content-Type": "application/json"},
        )
        res = conn.getresponse()
        if res.status != 200:
            raise RuntimeError(f"Helix agent API returned HTTP {res.status}")
        return json.loads(res.read())
    finally:
        conn.close()
