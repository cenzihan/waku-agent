"""SSH-only execution. No automatic local fallback or transfer of account files."""

import json
import subprocess
from pathlib import Path

from .auto import BASE
from .journal import digest, read


def remote(host, command, data=None, timeout=120):
    if host != "GPU1":
        raise ValueError("Unconfigured server")
    result = subprocess.run(
        [
            "ssh",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "ForwardAgent=no",
            "-o",
            "ConnectTimeout=10",
            host,
            command,
        ],
        input=data or b"",
        capture_output=True,
        check=False,
        timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError(
            f"Helix server job unavailable (SSH status {result.returncode}); local training disabled"
        )
    return result.stdout


def execute(source, n, seed, maps):
    config = BASE / "training-server.json"
    if not config.exists() or (BASE / "paused").exists():
        raise RuntimeError("Remote training unavailable; local execution disabled")
    host = read(config)["host"]
    raw = source.encode()
    sha = digest(raw)
    worker = digest(Path(__file__).with_name("remote_worker.cjs").read_bytes())
    job = json.dumps(
        {"source": source, "hash": sha, "seed": seed, "episodes": n, "maps": maps}, allow_nan=False
    ).encode()
    cmd = f"cd .helix-lab && echo '{worker}  worker.cjs' | sha256sum -c --status - && nice -n 10 node worker.cjs"
    result = json.loads(remote(host, cmd, job, timeout=3600))
    if result["hash"] != sha or [(r["seed"], r["seat"]) for r in result["games"]] != [
        (j, s) for j in maps for s in range(4)
    ]:
        raise ValueError("Job mismatch")
    return result
