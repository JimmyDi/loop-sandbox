"""Worker-side duplicate suppression. Unknown outcomes are never redispatched."""

import asyncio
import base64
import binascii
import json
import os
import sqlite3
import time
from pathlib import Path

from fastapi import HTTPException

from loop_sandbox.contracts.echo import DesktopAction
from loop_sandbox.contracts.models import BrowserAction, FileEdit, FileWrite, ProcessCommand
from loop_sandbox.worker import desktop, files, processes
from loop_sandbox.worker.browser import run_browser
from loop_sandbox.worker.display_size import command

lock = asyncio.Lock()


def database():
    directory = Path(os.getenv("HOME", "/home/worker")) / ".echo"
    directory.mkdir(mode=0o700, exist_ok=True)
    db = sqlite3.connect(directory / "operations.sqlite3")
    db.execute(
        "CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY, digest TEXT, data TEXT)"
    )
    return db


def get(request):
    db = database()
    try:
        row = db.execute("SELECT data FROM operations WHERE id=?", (request,)).fetchone()
        if not row:
            raise HTTPException(404, "Worker operation not found")
        data = json.loads(row[0])
        if data["status"] == "running":
            data["status"] = "unknown"
        return data
    finally:
        db.close()


async def dispatch(root, state, body):
    name, arguments = body["name"], body["arguments"]
    zone = body.get("time_zone")
    if zone and getattr(state, "caller_zone", None) != zone:
        if os.getenv("ECHO_DESKTOP") == "1":
            await command(
                "xfconf-query",
                "-c",
                "xfce4-panel",
                "-p",
                "/plugins/plugin-8/timezone",
                "-n",
                "-t",
                "string",
                "-s",
                zone,
            )
        os.environ["TZ"] = zone
        time.tzset()
        state.caller_zone = zone
    if name == "upload_file":
        try:
            data = base64.b64decode(arguments["base64"], validate=True)
        except (ValueError, binascii.Error):
            raise HTTPException(422, "Invalid base64") from None
        if len(data) > 20_000_000:
            raise HTTPException(413, "Upload exceeds 20 MB")
        target = files.resolve_path(root, arguments["path"])
        files.replace_file(target, data)
        return {"bytes": len(data)}
    if name == "exec":
        return await processes.start(root, ProcessCommand(**arguments))
    if name == "get_process":
        return processes.get(arguments["process_id"], arguments.get("cursor", 0))
    if name == "cancel_process":
        return await processes.cancel(arguments["process_id"])
    if name == "browser":
        result = await run_browser(state, BrowserAction(**arguments))
        await desktop.invalidate()
        return result
    if name == "desktop":
        if os.getenv("ECHO_DESKTOP") != "1":
            raise HTTPException(409, "Desktop not enabled")
        return await desktop.run(DesktopAction(**arguments))
    if name == "read_file":
        return files.read_file(root, arguments["path"])
    if name == "write_file":
        return files.write_file(root, FileWrite(**arguments))
    if name == "edit_file":
        return files.edit_file(root, FileEdit(**arguments))
    target = files.resolve_path(root, arguments.get("path", "."))
    if not target.is_dir():
        raise HTTPException(404, "Directory not found")
    entries = []
    for entry in target.iterdir():
        if len(entries) >= 1000:
            raise HTTPException(413, "Directory exceeds 1000 entries")
        entries.append({"name": entry.name, "directory": entry.is_dir()})
    return {"entries": entries}


async def execute(root, state, body):
    async with lock:
        db = database()
        try:
            row = db.execute(
                "SELECT digest, data FROM operations WHERE id=?", (body["request_id"],)
            ).fetchone()
            if row:
                if row[0] != body["digest"]:
                    raise HTTPException(409, "Worker request conflict")
                data = json.loads(row[1])
                if data["status"] == "running":
                    data["status"] = "unknown"
                return data
            data = {"status": "running"}
            db.execute(
                "INSERT INTO operations VALUES (?, ?, ?)",
                (body["request_id"], body["digest"], json.dumps(data)),
            )
            db.commit()
            try:
                data = {"status": "succeeded", "result": await dispatch(root, state, body)}
            except HTTPException as error:
                data = {
                    "status": "failed",
                    "error": {"status": error.status_code, "message": error.detail},
                }
            except Exception as error:
                detail = f"{type(error).__name__}: {str(error)[:400]}".strip(": ")
                data = {
                    "status": "failed",
                    "error": {"message": detail or "Worker operation failed"},
                }
            db.execute(
                "UPDATE operations SET data=? WHERE id=?", (json.dumps(data), body["request_id"])
            )
            db.commit()
            return data
        finally:
            db.close()
