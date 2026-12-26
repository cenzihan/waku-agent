"""Set or rotate a Windows credential without putting it on a command line."""

import getpass
import os
import subprocess
import sys
from pathlib import Path

from .vault import path


def main():
    if os.name != "nt" or not sys.stdin.isatty():
        raise RuntimeError("Use a local Windows terminal")
    key = getpass.getpass("Helix agent - OpenAI API key (hidden): ").strip()
    if not key.startswith("sk-") or any(c.isspace() for c in key):
        raise ValueError("Invalid key format")
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    code = """
    $ErrorActionPreference='Stop'
    Add-Type -AssemblyName System.Security
    $raw=[Text.Encoding]::ASCII.GetBytes([Console]::ReadLine())
    $data=[Security.Cryptography.ProtectedData]::Protect(
        $raw,$null,[Security.Cryptography.DataProtectionScope]::CurrentUser)
    [Console]::OpenStandardOutput().Write($data,0,$data.Length)
    """
    data = subprocess.run(
        [str(exe), "-NoProfile", "-NonInteractive", "-Command", code],
        input=key.encode("ascii") + b"\n",
        capture_output=True,
        timeout=15,
        check=True,
    ).stdout
    if not data:
        raise RuntimeError("Encryption failed")
    dst = path()
    dst.parent.mkdir(exist_ok=True)
    tmp = dst.with_suffix(".new")
    tmp.write_bytes(data)
    tmp.replace(dst)
    print("Helix agent credential saved for this Windows user.")


if __name__ == "__main__":
    main()
