"""Authenticated noVNC assets and WebSocket bridge; workers expose no public port."""

import asyncio
import time
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket
from fastapi.responses import HTMLResponse
from websockets.asyncio.client import connect

from loop_sandbox.server import desktop_sessions, echo_lifecycle, echo_operations
from loop_sandbox.server.auth import authentication_disabled, authorize
from loop_sandbox.server.client import forward

router = APIRouter(prefix="/echo/computers")


@router.get("/{sid}/desktop/{path:path}")
async def asset(sid: str, path: str, request: Request):
    if request.headers.get("authorization") or authentication_disabled():
        owner = await authorize(request.headers.get("authorization", ""))
    else:
        owner = desktop_sessions.resolve(request.cookies.get("echo_desktop"), sid)["owner"]
    data = echo_lifecycle.require(sid, owner)
    if not data["desktop"] or data["state"] != "running":
        raise HTTPException(409, "Running desktop required")
    if (
        not path
        or ".." in path.split("/")
        or not path.endswith((".html", ".js", ".css", ".svg", ".png", ".ico", ".json"))
    ):
        raise HTTPException(404, "Desktop asset not found")
    host = urlparse(data["url"]).hostname
    # Reuse connections without merging cookies across worker requests.
    client = request.app.state.desktop_assets
    result = await client.send(httpx.Request("GET", f"http://{host}:6080/{path}"))
    return Response(
        result.content,
        status_code=result.status_code,
        media_type=result.headers.get("content-type", "application/octet-stream"),
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/{sid}/desktop-session")
async def session(
    sid: str, request: Request, lease_id: str | None = None, owner: str = Depends(authorize)
):
    echo_lifecycle.require(sid, owner)
    if lease_id is not None:
        echo_operations.lease(sid, lease_id, kind="human")
    ticket = desktop_sessions.issue(owner, sid, lease_id)
    response = Response(status_code=201)
    response.set_cookie(
        "echo_desktop",
        ticket,
        max_age=600,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path="/echo/computers/" + sid,
    )
    return response


@router.get("/{sid}/preview")
async def preview(sid: str, request: Request):
    if request.headers.get("authorization") or authentication_disabled():
        owner = await authorize(request.headers.get("authorization", ""))
    else:
        owner = desktop_sessions.resolve(request.cookies.get("echo_desktop"), sid)["owner"]
    data = echo_lifecycle.require(sid, owner)
    if data["state"] != "running" or not data["desktop"]:
        raise HTTPException(409, "Running desktop required")
    result = await forward(sid, "GET", "/echo/desktop/preview")
    return Response(result.content, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get("/{sid}/watch")
async def watch(sid: str, request: Request):
    value = desktop_sessions.resolve(request.cookies.get("echo_desktop"), sid)
    echo_lifecycle.require(sid, value["owner"])
    return HTMLResponse(
        """<!doctype html><html><head><meta charset="utf-8"><title>Echo Computer</title>
        </head><body style="margin:0;background:#111">
        <img id="screen" alt="Desktop preview" style="width:100%;height:100vh;object-fit:contain">
        <script>
        const screen = document.getElementById('screen');
        let current;
        async function refresh() {
            try {
                const response = await fetch('./preview');
                if (response.status === 401 || response.status === 403) {
                    screen.removeAttribute('src');
                    if (current) URL.revokeObjectURL(current);
                    return;
                }
                if (response.ok) {
                    const next = URL.createObjectURL(await response.blob());
                    screen.src = next;
                    if (current) URL.revokeObjectURL(current);
                    current = next;
                }
            } catch (_) {
                // A temporary connection failure can recover on the next refresh.
            }
            setTimeout(refresh, 1000);
        }
        refresh();
        </script></body></html>""",
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' blob:; frame-ancestors 'self'",
        },
    )


@router.get("/{sid}/viewer")
async def viewer(sid: str, request: Request):
    ticket = request.cookies.get("echo_desktop")
    value = desktop_sessions.resolve(ticket, sid)
    echo_operations.lease(sid, value["lease"], kind="human")
    # Ticket remains HttpOnly; WebSocket authenticates with the same cookie.
    return HTMLResponse(
        """<!doctype html><html><head><meta charset="utf-8">
    <title>Echo Computer</title></head><body style="margin:0;background:#111">
    <div id="screen" style="height:100vh"></div><script type="module">
    import RFB from './desktop/core/rfb.js';
    const base = location.pathname.replace(/viewer$/, 'desktop-stream');
    const socket = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + base, 'binary');
    socket.addEventListener('open', () => socket.send('{}'), {once:true});
    const rfb = new RFB(document.getElementById('screen'), socket);
    rfb.scaleViewport = true;
    </script></body></html>""",
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'self'",
        },
    )


@router.websocket("/{sid}/desktop-stream")
async def stream(websocket: WebSocket, sid: str):
    origin = websocket.headers.get("origin")
    if origin and urlparse(origin).netloc != websocket.headers.get("host"):
        await websocket.close(code=1008)
        return
    # Authenticate in the first frame: never put bearer credentials in URLs.
    await websocket.accept(
        subprotocol="binary" if "binary" in websocket.scope.get("subprotocols", []) else None
    )
    try:
        async with asyncio.timeout(10):
            credentials = await websocket.receive_json()
        if not isinstance(credentials, dict):
            raise HTTPException(400, "Invalid stream credentials")
        is_watch = credentials.get("mode") == "watch"
        if credentials.get("token") or authentication_disabled():
            raw_token = credentials.get("token") or ""
            owner = await authorize(("Bearer " + raw_token) if raw_token else "")
            lease_id = credentials.get("lease_id")
        else:
            value = desktop_sessions.resolve(websocket.cookies.get("echo_desktop"), sid)
            owner, lease_id = value["owner"], value["lease"]
        data = echo_lifecycle.require(sid, owner)
        if data["state"] != "running" or not data["desktop"]:
            raise HTTPException(409, "Running desktop required")

        current = None if is_watch else echo_operations.lease(sid, lease_id, kind="human")
        host = urlparse(data["url"]).hostname
        port = 6081 if is_watch else 6080

        async with connect(
            f"ws://{host}:{port}/websockify",
            subprotocols=["binary"],
            max_size=4 * 1024 * 1024,
            compression=None,
            max_queue=4,
        ) as worker:

            async def to_worker():
                while True:
                    if current is not None:
                        echo_operations.lease(sid, current["lease_id"], kind="human")
                    message = await websocket.receive_bytes()
                    if current is not None:
                        echo_operations.lease(sid, current["lease_id"], kind="human")
                    await worker.send(message)

            async def to_client():
                async for message in worker:
                    if current is not None:
                        echo_operations.lease(sid, current["lease_id"], kind="human")
                    await websocket.send_bytes(message)

            async def deadline():
                while echo_lifecycle.require(sid, owner)["state"] == "running":
                    if current is not None and (
                        echo_operations.leases.get(sid) is not current
                        or current["expires_at"] <= time.time()
                    ):
                        break
                    await asyncio.sleep(1)

            tasks = [asyncio.create_task(fn()) for fn in (to_worker, to_client, deadline)]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except Exception:
        pass
    finally:
        await websocket.close()
