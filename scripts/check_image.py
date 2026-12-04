"""Check release image configuration and app-owned files in each saved layer."""

import argparse
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from scan_secrets import secret_match
from sensitive_rules import decoded, new_categories, risky_path

APP_ROOTS = {"app", "workspace", "credentials"}
MAX_SCAN_SIZE = 32 * 1024 * 1024
# Public fingerprint from docker-library/python's CPython 3.12 Dockerfile.
PYTHON_RELEASE_FINGERPRINT = "7169605F62C751356D054A26A821E680E5FA6305"
PYTHON_SIGNING_ENV = f"GPG_KEY={PYTHON_RELEASE_FINGERPRINT}"


def member_file(archive: tarfile.TarFile, name: str):
    member = archive.getmember(name)
    if not member.isfile():
        raise ValueError("Invalid image archive member")
    return archive.extractfile(member)


def config_strings(value):
    if isinstance(value, str):
        if value not in (PYTHON_SIGNING_ENV, f"ENV {PYTHON_SIGNING_ENV}"):
            yield value
    elif isinstance(value, dict):
        for name, child in value.items():
            yield name
            yield from config_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from config_strings(child)


def inspect_image(file: Path) -> set[str]:
    findings = set()
    contents = []
    size = 0

    def inspect(content: bytes, path: str = ""):
        nonlocal size
        size += len(content) + 2
        if size > MAX_SCAN_SIZE:
            raise ValueError("Image content exceeds scan limit")
        findings.update(new_categories(decoded(content), path))
        contents.append(content)

    with tarfile.open(file) as image:
        with member_file(image, "manifest.json") as manifest:
            data = json.load(manifest)
        if not isinstance(data, list) or not data:
            raise ValueError("Invalid image manifest")
        layers = set()
        for entry in data:
            with member_file(image, entry["Config"]) as config:
                raw_config = config.read(MAX_SCAN_SIZE + 1)
                if len(raw_config) > MAX_SCAN_SIZE:
                    raise ValueError("Image configuration exceeds scan limit")
                for value in config_strings(json.loads(raw_config)):
                    inspect(value.encode())
            layers.update(entry["Layers"])
        for name in sorted(layers):
            with (
                member_file(image, name) as layer_data,
                tarfile.open(fileobj=layer_data, mode="r|*") as layer,
            ):
                for member in layer:
                    parts = PurePosixPath(member.name).parts
                    if not parts or parts[0] not in APP_ROOTS:
                        continue
                    findings.update(new_categories(member.name))
                    if risky_path(member.name):
                        findings.add("High-risk path in image layer")
                    if member.isdir():
                        continue
                    if not member.isfile():
                        findings.add("Non-regular image entry requires review")
                        continue
                    if member.size > MAX_SCAN_SIZE - size:
                        raise ValueError("Image content exceeds scan limit")
                    with layer.extractfile(member) as content:
                        inspect(content.read(), member.name)
    if secret_match(b"\n\n".join(contents)):
        findings.add("Credential pattern in image configuration or app-owned layer files")
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", nargs="+")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="sandbox-image-check-") as temp:
            archive = Path(temp) / "image.tar"
            subprocess.run(
                ["docker", "image", "save", "--output", str(archive), "--", *args.images],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            findings = inspect_image(archive)
    except (
        OSError,
        EOFError,
        KeyError,
        TypeError,
        ValueError,
        tarfile.TarError,
        subprocess.SubprocessError,
    ):
        print("Image sensitive data check could not complete.", file=sys.stderr)
        return 1
    if findings:
        for finding in sorted(findings):
            print(f"Image scan blocked: {finding}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
