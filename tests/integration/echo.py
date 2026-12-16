"""Opt-in live Echo check; only creates/deletes its own computer."""

import asyncio
import base64
import json
import os
import uuid
from pathlib import Path

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosedOK


async def main():
    url = os.getenv("SANDBOX_BASE_URL", "http://127.0.0.1:8080")
    token = (
        os.getenv("DEMO_API_KEY")
        or json.loads(await asyncio.to_thread(Path(".loop-sandbox/credentials.json").read_text))[
            "token"
        ]
    )
    async with httpx.AsyncClient(
        base_url=url, headers={"Authorization": "Bearer " + token}, timeout=90
    ) as client:

        async def call(method, path, **kwargs):
            response = await client.request(method, path, **kwargs)
            response.raise_for_status()
            return response.json() if response.content else None

        created = await call(
            "POST", "/echo/computers", json={"request_id": "check-" + uuid.uuid4().hex}
        )
        root = "/echo/computers/" + created["sandbox_id"]
        try:
            for chat in ("echo-check-one", "echo-check-two"):
                await call("PUT", root + "/bindings", json={"conversation_id": chat})
            generation = created["generation"]
            actor = {
                "conversation_id": "echo-check-one",
                "agent_id": "check-agent",
                "execution_id": "check-run",
            }

            async def operation(name, arguments, request=None, lease=None):
                body = {
                    "request_id": request or uuid.uuid4().hex,
                    "generation": generation,
                    "actor": actor,
                    "name": name,
                    "arguments": arguments,
                }
                if lease:
                    body["lease_id"] = lease
                result = await call("POST", root + "/operations", json=body)
                assert result["status"] == "succeeded", result
                return result

            await operation(
                "write_file", {"path": "retained.txt", "content": "synthetic retained content"}
            )
            started = await operation("exec", {"command": "printf command-ok"}, "once")
            duplicate = await operation("exec", {"command": "printf command-ok"}, "once")
            assert started == duplicate
            pid = started["result"]["process_id"]
            for _ in range(50):
                status = await operation("get_process", {"process_id": pid})
                if not status["result"]["running"]:
                    break
                await asyncio.sleep(0.1)
            assert status["result"]["output"] == "command-ok"
            lease = await call(
                "POST", root + "/lease", json={"holder": "check-run", "kind": "agent"}
            )
            snapshot = await operation("desktop", {"action": "screenshot"}, lease=lease["lease_id"])
            assert base64.b64decode(snapshot["result"]["base64"]).startswith(
                bytes([137, 80, 78, 71])
            )
            await operation(
                "browser",
                {"action": "set_content", "text": "<h1>Echo desktop check</h1>"},
                lease=lease["lease_id"],
            )
            await call("POST", root + "/desktop-session")
            async with httpx.AsyncClient(base_url=url, cookies=client.cookies) as watcher:
                watch = await watcher.get(root + "/watch")
                assert watch.status_code == 200 and "./preview" in watch.text
                assert "desktop-stream" not in watch.text
                preview = await watcher.get(root + "/preview")
                assert preview.status_code == 200 and preview.headers["content-type"] == "image/png"
                assert preview.content.startswith(bytes([137, 80, 78, 71]))
            async with connect(
                url.replace("http", "ws", 1) + root + "/desktop-stream", subprotocols=["binary"]
            ) as socket:
                await socket.send(json.dumps({"token": token, "mode": "watch"}))
                assert (await socket.recv()).startswith(b"RFB")
            async with connect(
                url.replace("http", "ws", 1) + root + "/desktop-stream", subprotocols=["binary"]
            ) as socket:
                await socket.send(json.dumps({"token": token}))
                try:
                    await asyncio.wait_for(socket.recv(), timeout=5)
                except ConnectionClosedOK:
                    pass
                else:
                    raise AssertionError("Interactive RFB requires a human desktop lease")
            await call("DELETE", root + "/lease/" + lease["lease_id"])
            human = await call(
                "POST", root + "/lease", json={"holder": "check-user", "kind": "human"}
            )
            async with connect(
                url.replace("http", "ws", 1) + root + "/desktop-stream", subprotocols=["binary"]
            ) as socket:
                await socket.send(json.dumps({"token": token, "lease_id": human["lease_id"]}))
                assert (await socket.recv()).startswith(b"RFB")
            await call("POST", root + "/desktop-session", params={"lease_id": human["lease_id"]})
            assert (await client.get(root + "/viewer")).status_code == 200
            assert (await client.get(root + "/desktop/core/rfb.js")).status_code == 200
            await call("DELETE", root + "/lease/" + human["lease_id"])
            await call("POST", root + "/stop")
            restarted = await call("POST", root + "/start")
            generation = restarted["generation"]
            actor["conversation_id"] = "echo-check-two"
            assert (await operation("read_file", {"path": "retained.txt"}))["result"][
                "content"
            ] == "synthetic retained content"
            await call("POST", root + "/stop")
            rebuilt = await call("POST", root + "/rebuild")
            generation = rebuilt["generation"]
            assert (await operation("read_file", {"path": "retained.txt"}))["result"][
                "content"
            ] == "synthetic retained content"
            print(
                "PASS: Echo shared files, request dedup, processes, PNG, visible browser, RFB takeover, restart and rebuild retention"
            )
        finally:
            await call("DELETE", root, params={"delete_files": "true"})


asyncio.run(main())
