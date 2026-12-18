"""Explicit persistent-computer API; no implicit Agent or conversation permissions."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Header, HTTPException, Response

from loop_sandbox.contracts.echo import EchoBinding, EchoCreate, EchoOperation, LeaseRequest
from loop_sandbox.server import echo_lifecycle, echo_operations, echo_store
from loop_sandbox.server.auth import authorize
from loop_sandbox.server.client import forward

router = APIRouter(prefix="/echo")


def caller_zone(x_loop_time_zone: str | None = Header(default=None, max_length=128)):
    if x_loop_time_zone is not None:
        try:
            ZoneInfo(x_loop_time_zone)
        except (ValueError, ZoneInfoNotFoundError, OSError):
            raise HTTPException(422, "Invalid IANA time zone") from None
    return x_loop_time_zone


@router.post("/computers")
async def create(
    body: EchoCreate, owner: str = Depends(authorize), zone: str | None = Depends(caller_zone)
):
    return await echo_lifecycle.create(owner, body, zone)


@router.get("/computers")
def list_computers(owner: str = Depends(authorize)):
    return [
        echo_lifecycle.summary(sid, data)
        for sid, _, data in echo_store.computers(owner)
        if data["state"] != "destroyed"
    ]


@router.get("/computers/{sid}")
def get_computer(sid: str, owner: str = Depends(authorize)):
    return echo_lifecycle.summary(sid, echo_lifecycle.require(sid, owner))


@router.post("/computers/{sid}/start")
async def start(sid: str, owner: str = Depends(authorize)):
    return await echo_lifecycle.power(sid, owner, True)


@router.post("/computers/{sid}/stop")
async def stop(sid: str, force: bool = False, owner: str = Depends(authorize)):
    return await echo_lifecycle.power(sid, owner, False, force)


@router.post("/computers/{sid}/rebuild")
async def rebuild(sid: str, owner: str = Depends(authorize)):
    return await echo_lifecycle.rebuild(sid, owner)


@router.delete("/computers/{sid}")
async def destroy(sid: str, delete_files: bool = False, owner: str = Depends(authorize)):
    return await echo_lifecycle.destroy(sid, owner, delete_files)


@router.put("/computers/{sid}/bindings")
def bind(sid: str, body: EchoBinding, owner: str = Depends(authorize)):
    echo_lifecycle.require(sid, owner)
    with echo_store.database() as db:
        db.execute(
            "INSERT OR REPLACE INTO bindings VALUES (?, ?, ?)", (owner, body.conversation_id, sid)
        )
    return {"sandbox_id": sid, "conversation_id": body.conversation_id}


@router.delete("/computers/{sid}/bindings/{conversation_id}")
def unbind(sid: str, conversation_id: str, owner: str = Depends(authorize)):
    echo_lifecycle.require(sid, owner)
    with echo_store.database() as db:
        db.execute(
            "DELETE FROM bindings WHERE owner=? AND conversation=? AND sandbox=?",
            (owner, conversation_id, sid),
        )
    return {"removed": True}


@router.post("/computers/{sid}/operations")
async def execute(
    sid: str,
    body: EchoOperation,
    owner: str = Depends(authorize),
    zone: str | None = Depends(caller_zone),
):
    return await echo_operations.execute(sid, owner, body, zone)


@router.get("/computers/{sid}/operations/{request_id}")
async def operation(sid: str, request_id: str, owner: str = Depends(authorize)):
    return await echo_operations.get(sid, owner, request_id)


@router.post("/computers/{sid}/lease")
async def acquire(sid: str, body: LeaseRequest, owner: str = Depends(authorize)):
    return await echo_operations.acquire(sid, owner, body)


@router.delete("/computers/{sid}/lease/{lease_id}")
async def release(sid: str, lease_id: str, owner: str = Depends(authorize)):
    return await echo_operations.release(sid, owner, lease_id)


@router.get("/computers/{sid}/download")
async def download(sid: str, path: str, conversation_id: str, owner: str = Depends(authorize)):
    echo_operations.binding(sid, owner, conversation_id)
    result = await forward(sid, "GET", "/echo/download", params={"path": path})
    return Response(result.content, media_type="application/octet-stream")
