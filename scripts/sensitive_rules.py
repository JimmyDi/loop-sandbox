"""Shared checks for sensitive names and text without disclosing matches."""

import re
from collections import Counter
from pathlib import PurePosixPath

EMAIL = re.compile(r"[\w.%+-]+@(?:[a-z0-9-]+\.)+[a-z]{2,63}\b", re.I | re.ASCII)
NOREPLY = re.compile(r"(?:\d+\+)?[\w-]+(?:\[bot\])?@users\.noreply\.github\.com", re.I | re.ASCII)
HOME = re.compile(r"(?:/(?:Users|home)/|[a-z]:[\\/]+Users[\\/]+)([^\\/\s]+)[\\/]", re.I)
EXAMPLE_USERS = {"example", "fixture", "placeholder", "user", "username", "yourname", "your-user"}
EXAMPLE_DOMAINS = {"example.com", "example.net", "example.org"}
RUNTIME_PARTS = {".git", ".venv", "artifacts", "dist", ".loop-sandbox", ".ds_store"}
RISKY_SUFFIX = re.compile(r"\.(?:logs?|sqlite3?(?:-wal|-shm)?|key|pem)$", re.I)
LICENSE = re.compile(r"licen[cs]e(?:\.[\w-]+)?", re.I)


def public_email(value: str) -> bool:
    return NOREPLY.fullmatch(value) is not None or value.lower() == "noreply@github.com"


def risky_path(path: str) -> bool:
    parts = PurePosixPath(path.replace("\\", "/")).parts
    return any(
        part in RUNTIME_PARTS
        or part == ".env"
        or (part.startswith(".env.") and part != ".env.example")
        or RISKY_SUFFIX.search(part)
        for part in (part.lower() for part in parts)
    )


def matches(text: str, path: str = "", *, email: bool = True) -> Counter[tuple[str, str]]:
    results = Counter(
        ("Local home path", match.group())
        for match in HOME.finditer(text)
        if match[1].lower() not in EXAMPLE_USERS
    )
    if email and not LICENSE.fullmatch(PurePosixPath(path).name):
        for match in EMAIL.finditer(text):
            value = match.group()
            domain = value.rsplit("@", 1)[1].lower()
            if (
                not public_email(value)
                and domain not in EXAMPLE_DOMAINS
                and not domain.endswith((".example", ".invalid", ".test"))
            ):
                results["Email address", value] += 1
    return results


def new_categories(text: str, path: str = "", previous: str = "") -> set[str]:
    return {category for category, _ in matches(text, path) - matches(previous, path)}


def decoded(content: bytes) -> str:
    if b"\x00" in content:
        return ""
    try:
        return content.decode()
    except UnicodeDecodeError:
        return ""
