import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from loop_sandbox.contracts.echo import Actor, EchoOperation, LeaseRequest
from loop_sandbox.server import echo_lifecycle, echo_operations, echo_store
from loop_sandbox.worker import echo_operations as worker


@pytest.fixture
def computer(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHO_DATABASE", str(tmp_path / "echo.db"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ECHO_WORKER", "1")
    echo_operations.locks.clear()
    echo_operations.leases.clear()
    echo_lifecycle.active.clear()
    echo_store.save_computer(
        "computer",
        "owner",
        {
            "state": "running",
            "generation": 1,
            "desktop": True,
            "idle_seconds": 900,
            "last_used": 0,
            "container": "container",
            "url": "http://worker:8000",
        },
    )
    with echo_store.database() as db:
        for conversation in ("chat-one", "chat-two"):
            db.execute("INSERT INTO bindings VALUES (?, ?, ?)", ("owner", conversation, "computer"))
    yield tmp_path
    echo_operations.locks.clear()
    echo_operations.leases.clear()
    echo_lifecycle.active.clear()


def request(request_id="request", conversation="chat-one"):
    return EchoOperation(
        request_id=request_id,
        generation=1,
        actor=Actor(conversation_id=conversation, agent_id="agent", execution_id="run"),
        name="exec",
        arguments={"command": "printf hello"},
    )


def test_shared_binding_dedup_and_request_conflict(computer, monkeypatch):
    forward = AsyncMock(
        return_value=SimpleNamespace(
            json=lambda: {"status": "succeeded", "result": {"process_id": "process"}}
        )
    )
    monkeypatch.setattr(echo_operations, "forward", forward)

    async def scenario():
        first, second = await asyncio.gather(
            echo_operations.execute("computer", "owner", request()),
            echo_operations.execute("computer", "owner", request()),
        )
        assert first == second and forward.await_count == 1
        await echo_operations.execute("computer", "owner", request("other", "chat-two"))
        assert forward.await_count == 2
        with pytest.raises(HTTPException) as error:
            await echo_operations.execute("computer", "owner", request(conversation="chat-two"))
        assert error.value.status_code == 409
        with pytest.raises(HTTPException) as error:
            await echo_operations.execute("computer", "owner", request("unbound", "private"))
        assert error.value.status_code == 403

    asyncio.run(scenario())


def test_unknown_request_is_queried_without_replay(computer, monkeypatch):
    forward = AsyncMock(side_effect=HTTPException(502, "Unavailable"))
    monkeypatch.setattr(echo_operations, "forward", forward)

    async def scenario():
        result = await echo_operations.execute("computer", "owner", request())
        assert result["status"] == "unknown"
        result = await echo_operations.execute("computer", "owner", request())
        assert result["status"] == "unknown" and forward.await_count == 1
        forward.side_effect = None
        forward.return_value = SimpleNamespace(
            json=lambda: {"status": "succeeded", "result": {"process_id": "original"}}
        )
        recovered = await echo_operations.get("computer", "owner", "request")
        assert recovered["result"]["process_id"] == "original"
        assert forward.call_args.args[1] == "GET"

    asyncio.run(scenario())


def test_generation_validation_and_untrusted_arguments(computer, monkeypatch):
    forward = AsyncMock()
    monkeypatch.setattr(echo_operations, "forward", forward)

    async def scenario():
        for body in (
            request().model_copy(update={"generation": 2}),
            request().model_copy(update={"arguments": {"command": "echo hi", "extra": True}}),
        ):
            with pytest.raises(HTTPException) as error:
                await echo_operations.execute("computer", "owner", body)
            assert error.value.status_code in (409, 422)
        assert forward.await_count == 0

    asyncio.run(scenario())


def test_desktop_lease_takeover_and_execution_identity(computer, monkeypatch):
    monkeypatch.setattr(
        echo_operations, "forward", AsyncMock(return_value=SimpleNamespace(json=lambda: {}))
    )

    async def scenario():
        agent = await echo_operations.acquire(
            "computer", "owner", LeaseRequest(holder="run", kind="agent")
        )
        with pytest.raises(HTTPException):
            await echo_operations.acquire(
                "computer", "owner", LeaseRequest(holder="user", kind="human")
            )
        with pytest.raises(HTTPException):
            echo_operations.lease("computer", agent["lease_id"], "another-run", "agent")
        await echo_operations.release("computer", "owner", agent["lease_id"])
        human = await echo_operations.acquire(
            "computer", "owner", LeaseRequest(holder="user", kind="human")
        )
        body = request().model_copy(
            update={
                "name": "desktop",
                "arguments": {"action": "screenshot"},
                "lease_id": human["lease_id"],
            }
        )
        with pytest.raises(HTTPException) as error:
            await echo_operations.execute("computer", "owner", body)
        assert error.value.status_code == 403

    asyncio.run(scenario())


def test_worker_durable_dedup_and_partial_dispatch(computer, monkeypatch):
    import json

    dispatch = AsyncMock(return_value={"process_id": "original"})
    monkeypatch.setattr(worker, "dispatch", dispatch)
    body = {"request_id": "request", "digest": "digest", "name": "exec", "arguments": {}}

    async def scenario():
        first = await worker.execute(computer, SimpleNamespace(), body)
        second = await worker.execute(computer, SimpleNamespace(), body)
        assert first == second and dispatch.await_count == 1
        with pytest.raises(HTTPException):
            await worker.execute(computer, SimpleNamespace(), body | {"digest": "changed"})
        db = worker.database()
        db.execute(
            "INSERT INTO operations VALUES (?, ?, ?)",
            ("interrupted", "digest", json.dumps({"status": "running"})),
        )
        db.commit()
        db.close()
        result = await worker.execute(
            computer, SimpleNamespace(), body | {"request_id": "interrupted"}
        )
        assert result["status"] == "unknown" and dispatch.await_count == 1

    asyncio.run(scenario())


def test_worker_binary_upload_and_atomic_replacement(computer):
    import base64

    async def scenario():
        body = {
            "name": "upload_file",
            "arguments": {"path": "result.bin", "base64": base64.b64encode(b"synthetic").decode()},
        }
        await worker.dispatch(computer, SimpleNamespace(), body)
        assert (computer / "result.bin").read_bytes() == b"synthetic"
        with pytest.raises(HTTPException):
            await worker.dispatch(
                computer,
                SimpleNamespace(),
                body | {"arguments": {"path": "../escape", "base64": "aGk="}},
            )
        with pytest.raises(HTTPException):
            await worker.dispatch(
                computer,
                SimpleNamespace(),
                body | {"arguments": {"path": "file", "base64": "invalid!"}},
            )

    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["agent", "human"])
def test_resize_requires_matching_desktop_lease(computer, monkeypatch, kind):
    forward = AsyncMock(return_value=SimpleNamespace(json=lambda: {"status": "succeeded"}))
    monkeypatch.setattr(echo_operations, "forward", forward)

    async def scenario():
        lease = await echo_operations.acquire(
            "computer", "owner", LeaseRequest(holder="run", kind=kind)
        )
        body = request().model_copy(
            update={
                "name": "desktop",
                "arguments": {"action": "resize", "width": 960, "height": 1254},
            }
        )
        with pytest.raises(HTTPException) as missing:
            await echo_operations.execute("computer", "owner", body)
        assert missing.value.status_code == 409
        body.lease_id = lease["lease_id"]
        if kind == "human":
            with pytest.raises(HTTPException) as blocked:
                await echo_operations.execute(
                    "computer",
                    "owner",
                    body.model_copy(update={"arguments": {"action": "screenshot"}}),
                )
            assert blocked.value.status_code == 403
        result = await echo_operations.execute("computer", "owner", body)
        assert result["status"] == "succeeded"

    asyncio.run(scenario())


def test_zone_follows_operation_without_changing_replay(computer, monkeypatch):
    forward = AsyncMock(return_value=SimpleNamespace(json=lambda: {"status": "succeeded"}))
    monkeypatch.setattr(echo_operations, "forward", forward)
    for zone in ["Europe/Paris", "UTC"]:
        asyncio.run(echo_operations.execute("computer", "owner", request(), zone))
    assert forward.await_count == 1
    assert forward.await_args.kwargs["json"]["time_zone"] == "Europe/Paris"
