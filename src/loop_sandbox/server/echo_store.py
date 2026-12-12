"""Echo durable state, separate from legacy session generation bindings."""

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def database():
    path = Path(os.getenv("ECHO_DATABASE", "/data/echo.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.executescript(
        "CREATE TABLE IF NOT EXISTS computers (id TEXT PRIMARY KEY, owner TEXT, data TEXT);"
        "CREATE TABLE IF NOT EXISTS requests (owner TEXT, request TEXT, digest TEXT, sandbox TEXT, "
        "PRIMARY KEY(owner, request));"
        "CREATE TABLE IF NOT EXISTS bindings (owner TEXT, conversation TEXT, sandbox TEXT, "
        "PRIMARY KEY(owner, conversation));"
        "CREATE TABLE IF NOT EXISTS operations (sandbox TEXT, request TEXT, digest TEXT, data TEXT, "
        "PRIMARY KEY(sandbox, request));"
    )
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def save_computer(sid, owner, data):
    with database() as db:
        db.execute(
            "INSERT OR REPLACE INTO computers VALUES (?, ?, ?)", (sid, owner, json.dumps(data))
        )


def computer(sid, owner):
    with database() as db:
        row = db.execute(
            "SELECT data FROM computers WHERE id=? AND owner=?", (sid, owner)
        ).fetchone()
        return json.loads(row["data"]) if row else None


def computers(owner=None):
    with database() as db:
        rows = db.execute(
            "SELECT id, owner, data FROM computers"
            if owner is None
            else "SELECT id, owner, data FROM computers WHERE owner=?",
            () if owner is None else (owner,),
        ).fetchall()
        return [(row["id"], row["owner"], json.loads(row["data"])) for row in rows]


def save_operation(sid, request, digest, data):
    with database() as db:
        db.execute(
            "INSERT OR REPLACE INTO operations VALUES (?, ?, ?, ?)",
            (sid, request, digest, json.dumps(data)),
        )


def operation(sid, request):
    with database() as db:
        row = db.execute(
            "SELECT digest, data FROM operations WHERE sandbox=? AND request=?", (sid, request)
        ).fetchone()
        return (row["digest"], json.loads(row["data"])) if row else None


def pending_operations():
    with database() as db:
        rows = db.execute("SELECT sandbox, request, digest, data FROM operations").fetchall()
        return [
            (row["sandbox"], row["request"], row["digest"], json.loads(row["data"]))
            for row in rows
            if json.loads(row["data"]).get("status") == "running"
        ]
