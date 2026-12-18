"""Opt-in persistent computers. Legacy allocation and reaping remain unchanged."""

import asyncio
import hashlib
import json
import secrets
import time
import uuid

from fastapi import HTTPException

from loop_sandbox.runtime.docker import computer_power, computer_state, delete_computer, provision
from loop_sandbox.server import echo_store
from loop_sandbox.server.client import forward
from loop_sandbox.server.state import desktop_leases, echo_locks, records

lock = asyncio.Lock()
active = {}


def summary(sid, data):
    return {key: data[key] for key in ("state", "generation", "desktop", "idle_seconds")} | {
        "sandbox_id": sid,
    }


def require(sid, owner):
    data = echo_store.computer(sid, owner)
    if not data or data["state"] == "destroyed":
        raise HTTPException(404, "Echo computer not found")
    return data


async def ready(sid):
    async with asyncio.timeout(45):
        while True:
            try:
                await forward(sid, "GET", "/health")
                return
            except HTTPException:
                await asyncio.sleep(0.5)


async def create(owner, body, zone=None):
    digest = hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()
    async with lock:
        with echo_store.database() as db:
            row = db.execute(
                "SELECT digest, sandbox FROM requests WHERE owner=? AND request=?",
                (owner, body.request_id),
            ).fetchone()
        if row:
            if row["digest"] != digest:
                raise HTTPException(409, "Request ID conflicts with previous create")
            return summary(row["sandbox"], require(row["sandbox"], owner))
        if sum(data["state"] != "destroyed" for _, _, data in echo_store.computers()) >= 4:
            raise HTTPException(429, "At most four Echo computers")
        sid = uuid.uuid4().hex
        data = {
            "state": "creating",
            "generation": 1,
            "desktop": body.desktop,
            "time_zone": zone,
            "idle_seconds": body.idle_seconds,
            "last_used": time.time(),
            "token": secrets.token_urlsafe(32),
            "persistent": True,
        }
        with echo_store.database() as db:
            db.execute(
                "INSERT INTO requests VALUES (?, ?, ?, ?)", (owner, body.request_id, digest, sid)
            )
            db.execute("INSERT INTO computers VALUES (?, ?, ?)", (sid, owner, json.dumps(data)))
        try:
            allocation = asyncio.create_task(
                asyncio.to_thread(
                    provision,
                    sid,
                    data["token"],
                    persistent=True,
                    desktop=body.desktop,
                    time_zone=zone,
                )
            )
            try:
                rec = await asyncio.shield(allocation)
            except asyncio.CancelledError:
                rec = await allocation
                data.update(rec)
                raise
            data.update(rec)
            records[sid] = rec | {"expires_at": float("inf")}
            await ready(sid)
            data["state"] = "running"
        except BaseException:
            data["state"] = "error"
            raise
        finally:
            echo_store.save_computer(sid, owner, data)
        return summary(sid, data)


async def power(sid, owner, start, force=False):
    async with echo_locks.setdefault(sid, asyncio.Lock()):
        data = require(sid, owner)
        if start and data["state"] == "running" or not start and data["state"] == "stopped":
            return summary(sid, data)
        if not start and active.get(sid, 0) and not force:
            raise HTTPException(409, "Computer has active operations")
        if "container" not in data:
            raise HTTPException(409, "Allocation incomplete; destroy and create a new computer")
        if not start and not force:
            lease = desktop_leases.get(sid)
            if lease and lease["expires_at"] > time.time():
                raise HTTPException(409, "Computer has an active desktop controller")
            status = (await forward(sid, "GET", "/echo/processes/active")).json()
            if status["active"]:
                raise HTTPException(409, "Computer has active processes")
        data["state"] = "starting" if start else "stopping"
        echo_store.save_computer(sid, owner, data)
        try:
            await asyncio.to_thread(computer_power, data, start)
            records[sid] = data | {"expires_at": float("inf")}
            if start:
                await ready(sid)
                data["generation"] += 1
            desktop_leases.pop(sid, None)
            data["state"] = "running" if start else "stopped"
            data["last_used"] = time.time()
        except BaseException:
            data["state"] = "error"
            raise
        finally:
            echo_store.save_computer(sid, owner, data)
        return summary(sid, data)


async def destroy(sid, owner, delete_files=False):
    async with echo_locks.setdefault(sid, asyncio.Lock()):
        data = require(sid, owner)
        data["state"] = "destroying"
        echo_store.save_computer(sid, owner, data)
        await asyncio.to_thread(delete_computer, data, sid, delete_files)
        data["state"] = "destroyed"
        data.pop("token", None)
        records.pop(sid, None)
        desktop_leases.pop(sid, None)
        echo_store.save_computer(sid, owner, data)
        return {"sandbox_id": sid, "state": "destroyed", "files_deleted": delete_files}


async def restore():
    desktop_leases.clear()
    for sid, owner, data in echo_store.computers():
        if data["state"] == "destroyed":
            continue
        if "container" not in data:
            data["state"] = "error"
        else:
            try:
                state = await asyncio.to_thread(computer_state, data)
                data["state"] = (
                    "running" if state == "running" else "stopped" if state == "exited" else "error"
                )
                if data["state"] == "running":
                    await asyncio.to_thread(computer_power, data, True)
                    records[sid] = data | {"expires_at": float("inf")}
            except Exception:
                data["state"] = "error"
                records.pop(sid, None)
        echo_store.save_computer(sid, owner, data)
    for sid, request, digest, data in echo_store.pending_operations():
        data["status"] = "unknown"
        echo_store.save_operation(sid, request, digest, data)


async def reap():
    for sid, owner, data in echo_store.computers():
        if data["state"] != "running" or active.get(sid, 0):
            continue
        if time.time() - data["last_used"] < data["idle_seconds"]:
            continue
        try:
            status = (await forward(sid, "GET", "/echo/processes/active")).json()
            if status["active"]:
                continue
            await power(sid, owner, False)
        except HTTPException:
            continue


async def rebuild(sid, owner):
    async with echo_locks.setdefault(sid, asyncio.Lock()):
        data = require(sid, owner)
        if data["state"] not in ("stopped", "error"):
            raise HTTPException(409, "Stop computer before rebuilding")
        if "container" in data:
            await asyncio.to_thread(delete_computer, data, sid, False)
        data["state"] = "creating"
        data["token"] = secrets.token_urlsafe(32)
        data["generation"] += 1
        echo_store.save_computer(sid, owner, data)
        allocation = asyncio.create_task(
            asyncio.to_thread(
                provision,
                sid,
                data["token"],
                persistent=True,
                desktop=data["desktop"],
                retain_volumes=True,
                time_zone=data.get("time_zone"),
            )
        )
        try:
            try:
                rec = await asyncio.shield(allocation)
            except asyncio.CancelledError:
                data.update(await allocation)
                raise
            data.update(rec)
            records[sid] = rec | {"expires_at": float("inf")}
            await ready(sid)
            data["state"] = "running"
            data["last_used"] = time.time()
        except BaseException:
            data["state"] = "error"
            raise
        finally:
            echo_store.save_computer(sid, owner, data)
        return summary(sid, data)
