"""Echo MCP: separate endpoint with trusted, per-execution header identity."""

import json
import re

from fastapi import HTTPException
from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ImageContent, TextContent
from starlette.requests import Request
from starlette.responses import JSONResponse

from loop_sandbox.contracts.echo import Actor, EchoOperation
from loop_sandbox.server.auth import authorize
from loop_sandbox.server.echo_operations import execute

mcp = FastMCP(
    "Echo Computer",
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
    instructions="Explicit shared persistent computer. Request IDs must be stable across retries. Never replay an unknown operation; query its status through the host.",
)


@mcp.tool()
async def computer_operation(
    request_id: str, generation: int, name: str, arguments: dict, ctx: Context
):
    """Execute file/process/browser/desktop operations in the host-bound computer."""
    request = ctx.request_context.request
    headers = request.headers
    body = EchoOperation(
        request_id=request_id,
        generation=generation,
        actor=Actor(
            conversation_id=headers["echo-conversation-id"],
            agent_id=headers["echo-agent-id"],
            execution_id=headers["echo-execution-id"],
        ),
        name=name,
        arguments=arguments,
        lease_id=headers.get("echo-lease-id"),
    )
    result = await execute(headers["echo-sandbox-id"], request.scope["loop.client_id"], body)
    payload = result.get("result", {})
    if "base64" in payload and "mime_type" in payload:
        image = payload["base64"]
        metadata = result | {
            "result": {key: value for key, value in payload.items() if key != "base64"}
        }
        return [
            TextContent(type="text", text=json.dumps(metadata)),
            ImageContent(type="image", data=image, mimeType=payload["mime_type"]),
        ]
    return result


@mcp.tool()
async def operation_status(request_id: str, ctx: Context):
    """Query an existing request without dispatching it again."""
    from loop_sandbox.server.echo_operations import get

    request = ctx.request_context.request
    return await get(
        request.headers["echo-sandbox-id"], request.scope["loop.client_id"], request_id
    )


class EchoMcp:
    def __init__(self):
        self.app = mcp.streamable_http_app()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            request = Request(scope)
            try:
                scope["loop.client_id"] = await authorize(request.headers.get("authorization", ""))
                for name in (
                    "echo-sandbox-id",
                    "echo-conversation-id",
                    "echo-agent-id",
                    "echo-execution-id",
                ):
                    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request.headers.get(name, "")):
                        raise HTTPException(400, "Host-provided Echo identity headers required")
            except HTTPException as error:
                await JSONResponse({"error": error.detail}, status_code=error.status_code)(
                    scope, receive, send
                )
                return
        await self.app(scope, receive, send)


app = EchoMcp()
