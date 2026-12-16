"""Explicit Echo identities and versioned operations; never inferred from model text."""

from typing import Literal

from pydantic import Field

from loop_sandbox.contracts.models import StrictModel


class EchoCreate(StrictModel):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    idle_seconds: int = Field(default=900, ge=60, le=86400)
    desktop: bool = True


class Actor(StrictModel):
    conversation_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    agent_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    execution_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")


class EchoOperation(StrictModel):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    generation: int = Field(ge=1)
    actor: Actor
    name: Literal[
        "exec",
        "read_file",
        "write_file",
        "edit_file",
        "list_files",
        "get_process",
        "cancel_process",
        "browser",
        "desktop",
        "upload_file",
    ]
    arguments: dict = Field(default_factory=dict)
    lease_id: str | None = None


class EchoBinding(StrictModel):
    conversation_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")


class LeaseRequest(StrictModel):
    holder: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    kind: Literal["agent", "human"]
    seconds: int = Field(default=120, ge=10, le=600)


class DesktopAction(StrictModel):
    action: Literal["screenshot", "click", "type", "keypress", "scroll", "resize"]
    theme: Literal["light", "dark"] | None = None
    width: int | None = Field(default=None, ge=800, le=1920, strict=True)
    height: int | None = Field(default=None, ge=480, le=1920, strict=True)
    screenshot_id: str | None = None
    x: int = Field(default=0, ge=0, lt=1920)
    y: int = Field(default=0, ge=0, lt=1920)
    text: str = Field(default="", max_length=16000)
    key: str = Field(default="Return", pattern=r"^[A-Za-z0-9_+]{1,80}$")
    direction: Literal["up", "down", "left", "right"] = "down"
    amount: int = Field(default=1, ge=1, le=20)


class BinaryUpload(StrictModel):
    path: str = Field(min_length=1, max_length=4096)
    base64: str = Field(max_length=28_000_000)
