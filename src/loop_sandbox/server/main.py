"""Public HTTP application composition."""

import asyncio
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI

from loop_sandbox.integrations.mcp.app import app as mcp_app
from loop_sandbox.integrations.mcp.app import mcp
from loop_sandbox.integrations.mcp.echo import app as echo_mcp_app
from loop_sandbox.integrations.mcp.echo import mcp as echo_mcp
from loop_sandbox.integrations.model_agent.routes import router as agent_router
from loop_sandbox.server import echo_lifecycle
from loop_sandbox.server.auth import authentication_disabled, authorize, credentials
from loop_sandbox.server.desktop_stream import router as desktop_router
from loop_sandbox.server.lifecycle import lifespan
from loop_sandbox.server.routes import capabilities, health, sandboxes
from loop_sandbox.server.routes.echo import router as echo_router
from loop_sandbox.server.session_tools import monitors


@asynccontextmanager
async def application_lifespan(app):
    if not authentication_disabled():
        credentials()
    for key, default in (("SESSION_IDLE_SECONDS", "900"), ("SESSION_MAX_SECONDS", "3600")):
        if int(os.getenv(key, default)) < 1:
            raise RuntimeError(key + " must be a positive integer")
    async with lifespan(app), mcp.session_manager.run(), echo_mcp.session_manager.run():
        await echo_lifecycle.restore()

        async def echo_reaper():
            while True:
                await asyncio.sleep(10)
                await echo_lifecycle.reap()

        echo_task = asyncio.create_task(echo_reaper())
        try:
            async with httpx.AsyncClient(timeout=10, trust_env=False) as assets:
                app.state.desktop_assets = assets
                yield
        finally:
            echo_task.cancel()
            await asyncio.gather(echo_task, return_exceptions=True)
            for task in list(monitors):
                task.cancel()
            await asyncio.gather(*monitors, return_exceptions=True)


app = FastAPI(title="Loop Sandbox", lifespan=application_lifespan)
for router in (health.router, sandboxes.router, capabilities.router, agent_router):
    app.include_router(router, dependencies=[Depends(authorize)])

app.include_router(echo_router, dependencies=[Depends(authorize)])
app.include_router(desktop_router)

app.mount("/mcp", mcp_app)
app.mount("/echo-mcp", echo_mcp_app)
