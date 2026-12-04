"""Run Gitleaks without printing matched values or tool diagnostics."""

import os
import subprocess

IMAGE = (
    "ghcr.io/gitleaks/gitleaks:v8.24.2@"
    "sha256:b5918eb91b8d2473cec722f066abb4352e4ffdc4ec9f4283ec143aba9ec9ebc4"
)
CONFIG = "[extend]\nuseDefault = true\n"


def secret_match(content: bytes) -> bool:
    command = ["gitleaks"]
    if os.environ.get("SANDBOX_GITLEAKS_DOCKER") == "1":
        command = [
            "docker",
            "run",
            "--rm",
            "-i",
            "--network=none",
            "-e",
            "GITLEAKS_CONFIG_TOML",
            IMAGE,
        ]
    result = subprocess.run(
        [
            *command,
            "stdin",
            "--redact=100",
            "--no-banner",
            "--ignore-gitleaks-allow",
            "--exit-code=7",
        ],
        input=content,
        env={**os.environ, "GITLEAKS_CONFIG_TOML": CONFIG},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode not in {0, 7}:
        raise ValueError("Gitleaks could not complete the scan")
    return result.returncode == 7
