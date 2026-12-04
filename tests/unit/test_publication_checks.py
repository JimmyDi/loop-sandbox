import importlib
import io
import json
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.fixture
def publication(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    return importlib.import_module("check_sensitive")


def test_path_and_email_rules(publication):
    assert publication.risky_path("archive/src/.env.production")
    assert publication.risky_path("src/session.sqlite3-wal")
    assert publication.risky_path("src/signing.PEM")
    assert not publication.risky_path("source/.env.example")
    assert publication.public_email("123+public-handle@users.noreply.github.com")
    personal = "contributor" + "@" + "sample.dev"
    private_path = "/".join(("", "Users", "local-account", "code"))
    assert publication.new_categories(f"{personal} {private_path}") == {
        "Email address",
        "Local home path",
    }
    assert not publication.new_categories(personal, "LICENSE")
    assert not publication.new_categories(personal, "notes.md", personal)
    assert not publication.new_categories("contributor@example.org /Users/fixture/code")


def test_checks_each_commit_and_reports_removed_only_credentials(
    publication, monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(publication, "ROOT", tmp_path)
    noreply = "public-handle@users.noreply.github.com"
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "public-handle")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", noreply)
    monkeypatch.setattr(publication, "secret_match", lambda text: b"synthetic-credential" in text)

    def git(*args):
        return (
            subprocess.check_output(["git", *args], cwd=tmp_path, env=os.environ).decode().strip()
        )

    git("init", "-q")
    git("-c", "commit.gpgsign=false", "commit", "-qm", "Base", "--allow-empty")
    base = git("rev-parse", "HEAD")
    file = tmp_path / "notes.md"
    personal = "contributor" + "@" + "sample.dev"
    file.write_text(f"{personal}\nsynthetic-credential\n")
    git("add", "notes.md")
    git("-c", "commit.gpgsign=false", "commit", "-qm", "Intermediate change")
    intermediate = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", base)
    updates = f"refs/heads/topic {intermediate} refs/heads/topic {'0' * len(base)}\n"
    assert list(publication.push_updates("origin", updates)) == [([intermediate, f"^{base}"], b"")]
    git("rm", "notes.md")
    git("-c", "commit.gpgsign=false", "commit", "-qm", "Clean up")
    head = git("rev-parse", "HEAD")

    findings = publication.scan_range([f"{base}..{head}"])
    assert f"Email address in commit {intermediate[:12]}" in findings
    assert "Credential pattern in outgoing commits or tag annotation" in findings
    assert not publication.scan_range([f"{intermediate}..{head}"])
    output = capsys.readouterr().err
    assert "Credential pattern in removed lines" in output
    assert "synthetic-credential" not in output
    assert personal not in output


def test_archive_paths_and_image_layers(publication, monkeypatch, tmp_path):
    package = importlib.import_module("verify_package")
    with pytest.raises(SystemExit, match="high-risk archive member"):
        package.verify_paths(["loop_sandbox/.env.local"])
    package.verify_paths(["loop_sandbox/.env.example"])

    image = importlib.import_module("check_image")
    monkeypatch.setattr(image, "secret_match", lambda text: b"synthetic-credential" in text)

    def add(archive, name, data):
        member = tarfile.TarInfo(name)
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))

    def layer(name, data):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            add(archive, name, data)
        return buffer.getvalue()

    image_path = tmp_path / "image.tar"
    with tarfile.open(image_path, "w") as archive:
        manifest = [{"Config": "config.json", "Layers": ["first.tar", "second.tar"]}]
        add(archive, "manifest.json", json.dumps(manifest).encode())
        add(archive, "config.json", b"{}")
        add(archive, "first.tar", layer("app/.env.local", b"synthetic-credential"))
        add(archive, "second.tar", layer("app/.wh..env.local", b""))
    assert image.inspect_image(image_path) == {
        "High-risk path in image layer",
        "Credential pattern in image configuration or app-owned layer files",
    }


def test_docker_context_flags_nested_runtime_files(publication, tmp_path, capsys):
    context = importlib.import_module("check_docker_context")
    (tmp_path / ".env.example").touch()
    assert context.main(tmp_path) == 0
    nested = tmp_path / "src"
    nested.mkdir()
    (nested / ".env.staging").touch()
    assert context.main(tmp_path) == 1
    assert capsys.readouterr().err == "Docker context blocked: high-risk path\n"


def test_image_config_exempts_only_the_public_python_verification_fingerprint(publication):
    image = importlib.import_module("check_image")
    known_fingerprint = image.PYTHON_SIGNING_ENV
    another_value = "GPG_KEY=" + "A1" * 20
    configuration = {
        "Env": [known_fingerprint, another_value],
        "history": [{"created_by": f"ENV {known_fingerprint}"}],
    }
    assert list(image.config_strings(configuration)) == [
        "Env",
        another_value,
        "history",
        "created_by",
    ]
