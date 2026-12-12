"""Short-lived browser tickets. Credentials are kept out of desktop URLs."""

import secrets
import time

from fastapi import HTTPException

tickets = {}


def issue(owner, sid, lease_id=None):
    for key in list(tickets):
        if tickets[key]["expires_at"] <= time.time():
            tickets.pop(key, None)
    ticket = secrets.token_urlsafe(32)
    tickets[ticket] = {
        "owner": owner,
        "sandbox": sid,
        "lease": lease_id,
        "expires_at": time.time() + 600,
    }
    return ticket


def resolve(ticket, sid):
    value = tickets.get(ticket)
    if not value or value["sandbox"] != sid or value["expires_at"] <= time.time():
        raise HTTPException(401, "Desktop session expired")
    return value
