import asyncio
import time
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from loop_sandbox.contracts.echo import EchoCreate
from loop_sandbox.server import echo_lifecycle as lifecycle
from loop_sandbox.server import echo_store
from loop_sandbox.server.state import desktop_leases, echo_locks, records


@pytest.fixture
def environment(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHO_DATABASE", str(tmp_path / "echo.db"))
    records.clear()
    echo_locks.clear()
    desktop_leases.clear()
    lifecycle.active.clear()
    monkeypatch.setattr(lifecycle, "ready", AsyncMock())
    monkeypatch.setattr(lifecycle, "computer_power", lambda *args: None)
    monkeypatch.setattr(
        lifecycle,
        "provision",
        lambda *args, **kwargs: {
            "container": "container",
            "network": "network",
            "url": "http://worker:8000",
            "persistent": True,
        },
    )
    yield
    records.clear()
    echo_locks.clear()
    desktop_leases.clear()
    lifecycle.active.clear()


def test_create_dedup_stop_start_and_restart_retention(environment, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        lifecycle, "forward", AsyncMock(return_value=SimpleNamespace(json=lambda: {"active": 0}))
    )
    monkeypatch.setattr(lifecycle, "computer_state", lambda data: "running")

    async def scenario():
        first = await lifecycle.create("owner", EchoCreate(request_id="create", desktop=False))
        second = await lifecycle.create("owner", EchoCreate(request_id="create", desktop=False))
        assert first == second
        sid = first["sandbox_id"]
        with pytest.raises(HTTPException):
            lifecycle.require(sid, "other")
        with pytest.raises(HTTPException):
            await lifecycle.create("owner", EchoCreate(request_id="create", desktop=True))
        stopped = await lifecycle.power(sid, "owner", False)
        assert stopped["state"] == "stopped"
        started = await lifecycle.power(sid, "owner", True)
        assert started["generation"] == 2
        assert (await lifecycle.power(sid, "owner", True))["generation"] == 2
        records.clear()
        echo_store.save_operation(sid, "lost", "digest", {"status": "running"})
        await lifecycle.restore()
        assert records[sid]["persistent"]
        assert lifecycle.require(sid, "owner")["generation"] == 2
        assert echo_store.operation(sid, "lost")[1]["status"] == "unknown"

    asyncio.run(scenario())


def test_restore_failure_is_isolated_to_computer(environment, monkeypatch):
    def state(data):
        if data["container"] == "broken":
            raise RuntimeError("Synthetic Docker failure")
        return "running"

    monkeypatch.setattr(lifecycle, "computer_state", state)

    async def scenario():
        first = await lifecycle.create("owner", EchoCreate(request_id="first"))
        second = await lifecycle.create("owner", EchoCreate(request_id="second"))
        data = lifecycle.require(first["sandbox_id"], "owner")
        data["container"] = "broken"
        echo_store.save_computer(first["sandbox_id"], "owner", data)
        records.clear()
        await lifecycle.restore()
        assert lifecycle.require(first["sandbox_id"], "owner")["state"] == "error"
        assert second["sandbox_id"] in records

    asyncio.run(scenario())


def test_idle_stop_respects_processes_and_human_control(environment, monkeypatch):
    from types import SimpleNamespace

    status = {"active": 1}
    monkeypatch.setattr(
        lifecycle, "forward", AsyncMock(return_value=SimpleNamespace(json=lambda: status))
    )

    async def scenario():
        result = await lifecycle.create("owner", EchoCreate(request_id="create"))
        sid = result["sandbox_id"]
        data = lifecycle.require(sid, "owner")
        data["last_used"] = 0
        echo_store.save_computer(sid, "owner", data)
        await lifecycle.reap()
        assert lifecycle.require(sid, "owner")["state"] == "running"
        status["active"] = 0
        desktop_leases[sid] = {"expires_at": time.time() + 100}
        await lifecycle.reap()
        assert lifecycle.require(sid, "owner")["state"] == "running"
        desktop_leases.clear()
        await lifecycle.reap()
        assert lifecycle.require(sid, "owner")["state"] == "stopped"

    asyncio.run(scenario())


def test_rebuild_retains_files_and_explicit_destroy(environment, monkeypatch):
    deleted = []
    monkeypatch.setattr(
        lifecycle, "delete_computer", lambda data, sid, delete_files: deleted.append(delete_files)
    )

    async def scenario():
        result = await lifecycle.create("owner", EchoCreate(request_id="create"))
        sid = result["sandbox_id"]
        with pytest.raises(HTTPException):
            await lifecycle.rebuild(sid, "owner")
        await lifecycle.power(sid, "owner", False, force=True)
        rebuilt = await lifecycle.rebuild(sid, "owner")
        assert rebuilt["generation"] == 2 and deleted == [False]
        result = await lifecycle.destroy(sid, "owner", True)
        assert result["files_deleted"] and deleted == [False, True]
        assert sid not in records

    asyncio.run(scenario())


def test_destroy_failed_allocation_passes_delete_files_to_runtime(environment, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("Synthetic allocation failure")

    deleted = []
    monkeypatch.setattr(lifecycle, "provision", fail)
    monkeypatch.setattr(
        lifecycle, "delete_computer", lambda data, sid, delete_files: deleted.append(delete_files)
    )

    async def scenario():
        with pytest.raises(RuntimeError, match="Synthetic allocation failure"):
            await lifecycle.create("owner", EchoCreate(request_id="failed"))
        [(sid, _, data)] = echo_store.computers()
        assert data["state"] == "error" and "container" not in data
        result = await lifecycle.destroy(sid, "owner", True)
        assert result["files_deleted"] and deleted == [True]

    asyncio.run(scenario())


def test_caller_zone_is_validated_and_create_retries_reuse_computer(environment, monkeypatch):
    from loop_sandbox.server.routes.echo import caller_zone

    assert caller_zone(None) is None
    assert caller_zone("Asia/Tokyo") == "Asia/Tokyo"
    for invalid in ("../UTC", "Not/AZone", "", "/etc/localtime"):
        with pytest.raises(HTTPException) as error:
            caller_zone(invalid)
        assert error.value.status_code == 422
    zones = []
    provision = lifecycle.provision

    def record(*args, **kwargs):
        zones.append(kwargs["time_zone"])
        return provision(*args, **kwargs)

    monkeypatch.setattr(lifecycle, "provision", record)
    body = EchoCreate(request_id="zone-check")
    first = asyncio.run(lifecycle.create("owner", body, "Asia/Tokyo"))
    assert asyncio.run(lifecycle.create("owner", body, "UTC")) == first
    assert zones == ["Asia/Tokyo"]
