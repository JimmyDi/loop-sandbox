"""Durable dispatch attribution and desktop leases for shared Echo computers."""

import asyncio
import hashlib
import json
import secrets
import time

from fastapi import HTTPException
from pydantic import ValidationError

from loop_sandbox.contracts.echo import BinaryUpload, DesktopAction
from loop_sandbox.contracts.models import BrowserAction, FileEdit, FileWrite, ProcessCommand
from loop_sandbox.server import echo_lifecycle, echo_store
from loop_sandbox.server.client import forward
from loop_sandbox.server.state import desktop_leases, echo_locks

locks = echo_locks
leases = desktop_leases


def binding(sid, owner, conversation):
    echo_lifecycle.require(sid, owner)
    with echo_store.database() as db:
        row = db.execute(
            "SELECT sandbox FROM bindings WHERE owner=? AND conversation=?", (owner, conversation)
        ).fetchone()
    if not row or row["sandbox"] != sid:
        raise HTTPException(403, "Conversation is not bound to this computer")


def lease(sid, lease_id, holder=None, kind=None):
    current = leases.get(sid)
    if not current or current["expires_at"] <= time.time() or current["lease_id"] != lease_id:
        raise HTTPException(409, "Desktop lease missing or expired")
    if (
        holder is not None
        and current["holder"] != holder
        or kind is not None
        and current["kind"] != kind
    ):
        raise HTTPException(403, "Desktop lease belongs to another controller")
    return current


async def acquire(sid, owner, body):
    async with locks.setdefault(sid, asyncio.Lock()):
        data = echo_lifecycle.require(sid, owner)
        if data["state"] != "running" or not data["desktop"]:
            raise HTTPException(409, "Running desktop required")
        old = leases.get(sid)
        if old and old["expires_at"] > time.time():
            if old["holder"] != body.holder or old["kind"] != body.kind:
                raise HTTPException(409, "Desktop is already controlled; release its lease first")
            lease_id = old["lease_id"]
        else:
            await forward(sid, "POST", "/echo/desktop/invalidate")
            lease_id = secrets.token_urlsafe(24)
        value = {
            "lease_id": lease_id,
            "holder": body.holder,
            "kind": body.kind,
            "expires_at": time.time() + body.seconds,
        }
        if old and old["lease_id"] == lease_id:
            old.update(value)
        else:
            leases[sid] = value
        data["last_used"] = time.time()
        echo_store.save_computer(sid, owner, data)
        return leases[sid]


async def release(sid, owner, lease_id):
    async with locks.setdefault(sid, asyncio.Lock()):
        echo_lifecycle.require(sid, owner)
        lease(sid, lease_id)
        await forward(sid, "POST", "/echo/desktop/invalidate")
        leases.pop(sid, None)
        return {"released": True}


def validate(name, arguments):
    if name == "upload_file":
        return BinaryUpload(**arguments).model_dump()
    if name == "exec":
        return ProcessCommand(**arguments).model_dump()
    if name == "write_file":
        return FileWrite(**arguments).model_dump()
    if name == "edit_file":
        return FileEdit(**arguments).model_dump()
    if name == "browser":
        return BrowserAction(**arguments).model_dump()
    if name == "desktop":
        return DesktopAction(**arguments).model_dump()
    allowed = {
        "read_file": {"path"},
        "list_files": {"path"},
        "get_process": {"process_id", "cursor"},
        "cancel_process": {"process_id"},
    }
    if arguments.keys() - allowed[name]:
        raise HTTPException(422, "Unsupported operation arguments")
    if name == "get_process" and (
        type(arguments.get("cursor", 0)) is not int or arguments.get("cursor", 0) < 0
    ):
        raise HTTPException(422, "Cursor must be a nonnegative integer")
    if name == "list_files" and not isinstance(arguments.get("path", "."), str):
        raise HTTPException(422, "Path must be a string")
    if name in ("read_file", "get_process", "cancel_process"):
        key = "path" if name == "read_file" else "process_id"
        if not isinstance(arguments.get(key), str) or not arguments[key]:
            raise HTTPException(422, "Required operation argument missing")
    return arguments


async def execute(sid, owner, body, zone=None):
    binding(sid, owner, body.actor.conversation_id)
    try:
        arguments = validate(body.name, body.arguments)
    except ValidationError:
        raise HTTPException(422, "Invalid operation arguments") from None
    digest = hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()
    async with locks.setdefault(sid, asyncio.Lock()):
        data = echo_lifecycle.require(sid, owner)
        binding(sid, owner, body.actor.conversation_id)
        if data["state"] != "running" or data["generation"] != body.generation:
            raise HTTPException(409, "Computer state or generation changed")
        existing = echo_store.operation(sid, body.request_id)
        if existing:
            if existing[0] != digest:
                raise HTTPException(409, "Request ID conflicts with previous operation")
            return existing[1]
        if body.name == "desktop" and arguments["action"] == "resize":
            # Resizing is the only operation also available during human takeover.
            lease(sid, body.lease_id, body.actor.execution_id)
        elif body.name in ("desktop", "browser"):
            lease(sid, body.lease_id, body.actor.execution_id, "agent")
        record = {
            "request_id": body.request_id,
            "sandbox_id": sid,
            "generation": body.generation,
            "actor": body.actor.model_dump(),
            "name": body.name,
            "status": "running",
            "started_at": time.time(),
        }
        echo_store.save_operation(sid, body.request_id, digest, record)
        echo_lifecycle.active[sid] = echo_lifecycle.active.get(sid, 0) + 1
        try:
            response = await forward(
                sid,
                "POST",
                "/echo/operations",
                json={
                    "request_id": body.request_id,
                    "digest": digest,
                    "name": body.name,
                    "arguments": arguments,
                    **(
                        {"time_zone": zone}
                        if zone and body.name in ("browser", "desktop", "exec")
                        else {}
                    ),
                },
            )
            record.update(response.json())
        except (HTTPException, asyncio.CancelledError):
            record["status"] = "unknown"
        finally:
            record["finished_at"] = time.time()
            echo_store.save_operation(sid, body.request_id, digest, record)
            echo_lifecycle.active[sid] -= 1
            latest = echo_store.computer(sid, owner)
            if latest and latest["state"] != "destroyed":
                latest["last_used"] = time.time()
                echo_store.save_computer(sid, owner, latest)
        return record


async def get(sid, owner, request_id):
    data = echo_lifecycle.require(sid, owner)
    existing = echo_store.operation(sid, request_id)
    if not existing:
        raise HTTPException(404, "Operation not found")
    digest, record = existing
    if record["status"] in ("running", "unknown") and data["state"] == "running":
        try:
            response = await forward(sid, "GET", "/echo/operations/" + request_id)
            record.update(response.json())
            echo_store.save_operation(sid, request_id, digest, record)
        except HTTPException:
            record["status"] = "unknown"
    return record
