"""Clinic station settings, read from the environment (and from Models/clinic/.env if present).

Every secret belongs to the clinic and stays on its server:

  DATABASE_URL         postgresql://user:password@host:5432/dbname
  PATIENT_HASH_SALT    HMAC key for patient and record fingerprints (>= 16 chars).
                       Losing it means old fingerprints can no longer be checked;
                       leaking it lets anyone link ledger entries to patients.
  CLINIC_SECRET_KEY    signs the web session cookie
  NODE                 node executable (default: node on PATH)
  CLINIC_SESSION_HOURS how long a doctor stays signed in (default 8)

The Fabric connection itself (peer, CA, channel) is configured with the variables
documented in blockchain/gateway-client/fabric.js.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

CLINIC_DIR = Path(__file__).resolve().parent
MODELS_DIR = CLINIC_DIR.parent
GATEWAY_DIR = MODELS_DIR / "blockchain" / "gateway-client"
ENV_FILE = CLINIC_DIR / ".env"


def _load_env_file(path: Path = ENV_FILE):
    """Minimal KEY=VALUE reader; real environment variables take precedence."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file()


class ConfigError(RuntimeError):
    pass


def database_url() -> str:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        raise ConfigError("DATABASE_URL is not set (see Models/clinic/.env.example)")
    return url


def hash_salt() -> bytes:
    salt = os.environ.get("PATIENT_HASH_SALT", "")
    if len(salt) < 16:
        raise ConfigError("PATIENT_HASH_SALT must be set to a secret of at least 16 characters")
    return salt.encode()


def secret_key() -> str:
    key = os.environ.get("CLINIC_SECRET_KEY")
    if key:
        return key
    # Development only: sessions do not survive a restart.
    return secrets.token_hex(32)


NODE = os.environ.get("NODE", "node")
SESSION_HOURS = float(os.environ.get("CLINIC_SESSION_HOURS", "8"))
