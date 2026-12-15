"""Bridge to the Fabric network through blockchain/gateway-client/clinic.js.

Secrets (passwords, the doctor's private key) are passed on stdin only.
"""

from __future__ import annotations

import json
import subprocess

from .config import GATEWAY_DIR, NODE


class LedgerError(RuntimeError):
    pass


def call(command: str, payload: dict | None = None, *args: str, timeout: float = 90) -> dict | list:
    try:
        result = subprocess.run(
            [NODE, str(GATEWAY_DIR / "clinic.js"), command, *args],
            input=json.dumps(payload or {}), capture_output=True, text=True,
            timeout=timeout, cwd=GATEWAY_DIR,
        )
    except FileNotFoundError as exc:
        raise LedgerError(f"Node.js not found ({NODE}): {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise LedgerError("the Fabric network did not answer in time") from exc
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    try:
        data = json.loads(lines[-1]) if lines else {}
    except json.JSONDecodeError:
        data = {"error": result.stdout[-300:] or result.stderr[-300:]}
    if result.returncode != 0 or (isinstance(data, dict) and "error" in data):
        message = data.get("error") if isinstance(data, dict) else None
        raise LedgerError(_readable(message or result.stderr.strip() or "unknown error"))
    return data


def _readable(message: str) -> str:
    lowered = message.lower()
    if "econnrefused" in lowered or "14 unavailable" in lowered or "no connection established" in lowered:
        return "the Fabric network is not reachable (is it running?)"
    if "authentication failure" in lowered or "authorization failure" in lowered:
        return "wrong username or password"
    return message


def enroll(username: str, password: str) -> dict:
    return call("enroll", {"username": username, "password": password})


def record_visit(identity: dict, visit: dict) -> dict:
    return call("record-visit", {"identity": identity, "visit": visit})


def verify_visit(identity: dict, patient_hash: str, v_month: float, record_hash: str) -> dict:
    return call("verify-visit", {"identity": identity, "patientHash": patient_hash,
                                 "vMonth": v_month, "recordHash": record_hash})


def patient_visits(identity: dict, patient_hash: str) -> list:
    return call("patient-visits", {"identity": identity, "patientHash": patient_hash})


def register_doctor(username: str) -> dict:
    return call("register-doctor", None, username)


def init_ledger(msps: str | None = None, roles: str | None = None) -> dict:
    return call("init-ledger", None, *[a for a in (msps, roles) if a is not None])
