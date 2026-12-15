"""Prepare confirmed transitions for the Fabric ledger, and optionally submit them.

    set PATIENT_HASH_SALT=<a long random secret kept by the clinic>
    python -m alzmarkov.ledger --limit 5          (from Models/: print records, submit nothing)
    python -m alzmarkov.ledger --submit           (send them through blockchain/gateway-client)

Each record holds only:
  * patientHash   HMAC-SHA256(salt, patient id). Without the salt, nobody can link
                  a hash back to an ADNI RID, even by trying every RID.
  * the confirmed transition (fromState -> toState, visit months)
  * recordHash    HMAC-SHA256(salt, full clinical record). The record stays off chain;
                  the hash lets the clinic later prove it was not edited.
  * modelVersion  sha256 of artifacts/model.json, and predictedProbability: what the
                  deployed model gave this transition beforehand (for auditing the model).
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import subprocess
import sys

from .config import MODELS_DIR
from .data import build_pairs, load_visits
from .forecast import Forecaster

GATEWAY_DIR = MODELS_DIR / "blockchain" / "gateway-client"
RECORD_FIELDS = ["RID", "V_MONTH", "DX", "AGE", "FEMALE", "PTEDUCAT", "APOE4",
                 "MMSE", "CDRSB", "FAQ", "HIPPO_Z"]


def get_salt() -> bytes:
    salt = os.environ.get("PATIENT_HASH_SALT", "")
    if len(salt) < 16:
        sys.exit("Set PATIENT_HASH_SALT to a secret of at least 16 characters. "
                 "It must stay with the clinic: anyone holding it can re-identify patients.")
    return salt.encode()


def _hmac(salt: bytes, message: str) -> str:
    return hmac.new(salt, message.encode(), hashlib.sha256).hexdigest()


def _clean(value):
    return None if value != value else value      # NaN -> None


def build_records(pairs, forecaster: Forecaster, salt: bytes) -> list[dict]:
    records = []
    states = forecaster.states
    for row in pairs.itertuples(index=False):
        r = row._asdict()
        clinical = {k: _clean(r[k]) for k in RECORD_FIELDS}
        covariates = {k: _clean(r[k]) for k in forecaster.covariates}
        P = forecaster.adjusted(r["DELTA_MONTHS"], covariates, "ctmc")
        records.append({
            "patientHash": _hmac(salt, f"patient:{r['RID']}"),
            "vMonth": float(r["V_MONTH"]),
            "nextVMonth": float(r["NEXT_V_MONTH"]),
            "fromState": r["DX"],
            "toState": r["NEXT_DX"],
            "recordHash": _hmac(salt, json.dumps(clinical, sort_keys=True)),
            "modelVersion": forecaster.version,
            "predictedProbability": round(float(P[states.index(r["DX"]), states.index(r["NEXT_DX"])]), 6),
        })
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=None, help="only the first N transitions")
    parser.add_argument("--submit", action="store_true", help="submit to the Fabric network")
    args = parser.parse_args()

    salt = get_salt()
    pairs = build_pairs(load_visits())
    if args.limit:
        pairs = pairs.head(args.limit)
    records = build_records(pairs, Forecaster.load(), salt)

    if not args.submit:
        print(json.dumps(records[:3], indent=2))
        print(f"{len(records)} records prepared (dry run: nothing submitted; add --submit)")
        return

    proc = subprocess.run(["node", "submit.js", "record"], input=json.dumps(records),
                          text=True, capture_output=True, cwd=GATEWAY_DIR)
    print(proc.stdout.strip())
    if proc.returncode != 0:
        print(proc.stderr.strip(), file=sys.stderr)
        sys.exit(proc.returncode)


if __name__ == "__main__":
    main()
