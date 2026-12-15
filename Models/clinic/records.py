"""Fingerprints that tie the clinic database to the ledger.

patient_hash(code)  HMAC-SHA256(salt, "patient:<code>"): the ledger's patient key.
record_hash(visit)  HMAC-SHA256(salt, canonical JSON of the visit record).

The canonical record lists every clinical value of the visit (and of the patient
that the model uses), so editing any of them in the database afterwards changes
the fingerprint, and the "Verify" check against the ledger fails.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import date
from decimal import Decimal

RECORD_VERSION = 1
DAYS_PER_MONTH = 365.25 / 12


def _hmac(salt: bytes, message: str) -> str:
    return hmac.new(salt, message.encode(), hashlib.sha256).hexdigest()


def patient_hash(salt: bytes, code: str) -> str:
    return _hmac(salt, f"patient:{code}")


def _num(value, digits):
    if value is None:
        return None
    return round(float(value), digits)


def canonical_record(patient: dict, visit: dict) -> dict:
    """The exact values that the fingerprint covers (fixed rounding, fixed keys)."""
    return {
        "v": RECORD_VERSION,
        "patient": patient["code"],
        "female": bool(patient["female"]),
        "education_years": int(patient["education_years"]),
        "apoe4": None if patient["apoe4"] is None else int(patient["apoe4"]),
        "visit_date": visit["visit_date"].isoformat() if isinstance(visit["visit_date"], date) else str(visit["visit_date"]),
        "v_month": _num(visit["v_month"], 2),
        "diagnosis": visit["diagnosis"],
        "age": _num(visit["age"], 1),
        "mmse": None if visit["mmse"] is None else int(visit["mmse"]),
        "cdrsb": _num(visit["cdrsb"], 1),
        "faq": None if visit["faq"] is None else int(visit["faq"]),
        "hippo_z": _num(visit["hippo_z"], 2),
        "notes": visit.get("notes") or "",
        "doctor": visit["doctor"],
    }


def record_hash(salt: bytes, patient: dict, visit: dict) -> str:
    return _hmac(salt, json.dumps(canonical_record(patient, visit), sort_keys=True, separators=(",", ":")))


def months_between(start: date, end: date) -> float:
    return round((end - start).days / DAYS_PER_MONTH, 2)


def age_at(birth: date, day: date) -> float:
    return round((day - birth).days / 365.25, 1)


def covariates(patient: dict, visit: dict) -> dict:
    """Model inputs (alzmarkov covariate names) from a patient and one of their visits."""
    def f(v):
        return None if v is None else float(v) if isinstance(v, (int, float, Decimal)) else v
    return {
        "AGE": f(visit["age"]),
        "FEMALE": 1.0 if patient["female"] else 0.0,
        "PTEDUCAT": float(patient["education_years"]),
        "APOE4": f(patient["apoe4"]),
        "MMSE": f(visit["mmse"]),
        "CDRSB": f(visit["cdrsb"]),
        "FAQ": f(visit["faq"]),
        "HIPPO_Z": f(visit["hippo_z"]),
    }
