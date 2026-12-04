"""Check outgoing commits for credential patterns and common private data."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

from scan_secrets import secret_match
from sensitive_rules import decoded, new_categories, public_email, risky_path

ROOT = Path(__file__).resolve().parents[1]
OID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
MAX_FILE_SIZE = 32 * 1024 * 1024


def git(*args: str) -> bytes:
    result = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode:
        raise ValueError("Git could not read the selected objects")
    return result.stdout


def object_id(value: str) -> str:
    if not OID.fullmatch(value):
        raise ValueError("Expected a full Git object ID")
    return value


def commit(value: str) -> str:
    return git("rev-parse", "--verify", object_id(value) + "^{commit}").decode().strip()


def push_updates(remote: str, updates: str):
    if not re.fullmatch(r"[\w][\w./-]*", remote) or ".." in remote:
        raise ValueError("Expected a named Git remote for pre-push scanning")
    known = (
        git("for-each-ref", "--format=%(objectname)", f"refs/remotes/{remote}/").decode().split()
    )
    for line in updates.splitlines():
        _, head, _, base = line.split()
        object_id(head)
        object_id(base)
        if set(head) == {"0"}:
            continue
        tip = commit(head)
        refs = [tip, *(f"^{oid}" for oid in known)]
        if set(base) != {"0"}:
            refs = [f"{commit(base)}..{tip}"]
        annotation = (
            git("cat-file", "tag", head) if git("cat-file", "-t", head) == b"tag\n" else b""
        )
        yield refs, annotation


def file_changes(oid: str, parent: str | None):
    options = ("--no-renames", "--no-ext-diff", "--no-textconv")
    if parent:
        args = ("diff", *options, parent, oid)
    else:
        args = ("diff-tree", "--root", "--no-commit-id", "-r", *options, oid)
    fields = git(*args, "--raw", "--no-abbrev", "-z", "--").split(b"\0")
    for header, path in zip(fields[0:-1:2], fields[1:-1:2], strict=True):
        old_mode, mode, old, new, _ = header.decode().lstrip(":").split()
        if set(new) != {"0"}:
            yield (
                path.decode(errors="replace"),
                old if old_mode.startswith("100") else "",
                new,
                mode,
            )


def patch_lines(patch: bytes) -> tuple[bytes, bytes]:
    added, removed = [], []
    in_hunk = False
    for line in patch.split(b"\n"):
        if line.startswith(b"diff --git "):
            in_hunk = False
            added.append(b"")
            removed.append(b"")
        elif line.startswith(b"@@ "):
            in_hunk = True
            added.append(b"")
            removed.append(b"")
        elif in_hunk and line.startswith(b"+"):
            added.append(line[1:])
        elif in_hunk and line.startswith(b"-"):
            removed.append(line[1:])
    return b"\n".join(added), b"\n".join(removed)


def scan_range(refs: list[str], annotation: bytes = b"") -> set[str]:
    if git("rev-parse", "--is-shallow-repository") != b"false\n":
        raise ValueError("Sensitive data checks require complete Git history")
    findings = new_categories(decoded(annotation))
    history = git("rev-list", "--parents", *refs, "--").decode().splitlines()
    new_content = [annotation]
    removed_content = []
    for row in history:
        oid, *parents = row.split()
        author, committer, message = git(
            "show", "-s", "--no-show-signature", "--format=%ae%x00%ce%x00%B", oid, "--"
        ).split(b"\0", 2)
        categories = new_categories(decoded(message))
        new_content.append(message)
        if not public_email(decoded(author)):
            categories.add("Non-public Author email")
        if not public_email(decoded(committer)):
            categories.add("Non-public Committer email")
        for path, old, new, mode in file_changes(oid, parents[0] if parents else None):
            categories.update(new_categories(path))
            if risky_path(path):
                categories.add("High-risk tracked path")
            if not mode.startswith("100"):
                categories.add("Non-regular change requires review")
                continue
            if any(int(git("cat-file", "-s", obj)) > MAX_FILE_SIZE for obj in (old, new) if obj):
                categories.add("Oversized change requires review")
                continue
            previous = decoded(git("cat-file", "blob", old)) if old else ""
            categories.update(new_categories(decoded(git("cat-file", "blob", new)), path, previous))
        added, removed = patch_lines(
            git(
                "show",
                "--format=",
                "--no-color",
                "--no-show-signature",
                "--no-renames",
                "--no-ext-diff",
                "--no-textconv",
                "--root",
                "--diff-merges=first-parent",
                "--unified=0",
                oid,
                "--",
            )
        )
        new_content.append(added)
        removed_content.append(removed)
        findings.update(f"{category} in commit {oid[:12]}" for category in categories)
    introduced = b"\n\n".join(new_content)
    removed = b"\n\n".join(removed_content)
    if secret_match(introduced):
        findings.add("Credential pattern in outgoing commits or tag annotation")
    elif removed.strip() and secret_match(removed):
        print(
            "Credential pattern in removed lines. Review target history and credential remediation.",
            file=sys.stderr,
        )
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--range", nargs=2, metavar=("BASE_SHA", "HEAD_SHA"))
    modes.add_argument("--pre-push", metavar="REMOTE")
    modes.add_argument("--tracked-paths", action="store_true")
    args = parser.parse_args()
    try:
        findings = set()
        if args.range:
            base, head = map(commit, args.range)
            findings.update(scan_range([f"{base}..{head}"]))
        elif args.pre_push:
            for refs, annotation in push_updates(args.pre_push, sys.stdin.read()):
                findings.update(scan_range(refs, annotation))
        else:
            for path in git("ls-files", "-z").split(b"\0"):
                if risky_path(path.decode(errors="replace")):
                    findings.add("High-risk path in Git index")
        if findings:
            print("Sensitive data check blocked:", file=sys.stderr)
            for finding in sorted(findings):
                print(f"- {finding}", file=sys.stderr)
            return 1
    except (OSError, ValueError):
        print(
            "Sensitive data check could not complete. Check Git history and Gitleaks availability.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
