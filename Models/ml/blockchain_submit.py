"""Submit patient state transitions to the Hyperledger Fabric ledger.

Reads output/patient_transitions_pairs.csv (same file the model trains on)
and output/hardware_parameters.json (used as the canonical model-version
artifact), then pushes each transition as a chaincode transaction via the
Node.js gateway-client bridge.
"""

import os
import sys
import json
import hashlib
import subprocess
from datetime import datetime, timezone

import pandas as pd

PAIRS_PATH = os.path.join("output", "patient_transitions_pairs.csv")
HARDWARE_PARAMS_PATH = os.path.join("output", "hardware_parameters.json")
GATEWAY_CLIENT_DIR = os.path.join(
    os.path.dirname(__file__), "..", "blockchain", "gateway-client"
)
SUBMIT_SCRIPT = os.path.join(GATEWAY_CLIENT_DIR, "submit.js")

# Set this to a real secret via env var before running in anything beyond a demo.
PATIENT_SALT = os.environ.get("PATIENT_HASH_SALT", "change-me-dev-only")

# From your metrics run — update if you retrain and get a new figure,
# or wire this to read from a metrics output file directly.
MODEL_ACCURACY = 0.9117


def hash_patient_id(rid) -> str:
    return hashlib.sha256(f"{PATIENT_SALT}:{rid}".encode()).hexdigest()


def hash_model_version(params_path: str) -> str:
    with open(params_path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def build_records(df: pd.DataFrame, model_hash: str) -> list[dict]:
    records = []
    now = datetime.now(timezone.utc).isoformat()

    for _, row in df.iterrows():
        if pd.isna(row["DX"]) or pd.isna(row["next_DX"]):
            continue

        records.append({
            "patientHash": hash_patient_id(row["RID"]),
            "vMonth": float(row["V_MONTH"]),
            "nextVMonth": float(row["next_V_MONTH"]),
            "deltaMonths": float(row["DELTA_MONTHS"]),
            "fromState": str(row["DX"]),
            "toState": str(row["next_DX"]),
            "mmse": None if pd.isna(row.get("MMSE")) else float(row["MMSE"]),
            "hippocampus": None if pd.isna(row.get("Hippocampus")) else float(row["Hippocampus"]),
            "modelVersionHash": model_hash,
            "modelAccuracy": MODEL_ACCURACY,
            "predictionSource": "software",
            "timestamp": now,
        })
    return records


def submit_batch(records: list[dict], batch_size: int = 50):
    for i in range(0, len(records), batch_size):
        batch = records[i:i + batch_size]
        proc = subprocess.run(
            ["node", SUBMIT_SCRIPT],
            input=json.dumps(batch),
            capture_output=True,
            text=True,
            cwd=GATEWAY_CLIENT_DIR,
        )
        if proc.returncode != 0:
            print(f"[ERROR] batch {i}-{i+len(batch)} failed:\n{proc.stderr}", file=sys.stderr)
        else:
            print(f"[OK] submitted batch {i}-{i+len(batch)} ({len(batch)} records)")


def main():
    if not os.path.exists(PAIRS_PATH):
        print(f"[ERROR] {PAIRS_PATH} not found", file=sys.stderr)
        sys.exit(1)
    if not os.path.exists(HARDWARE_PARAMS_PATH):
        print(f"[ERROR] {HARDWARE_PARAMS_PATH} not found — run export_weights.py first", file=sys.stderr)
        sys.exit(1)

    model_hash = hash_model_version(HARDWARE_PARAMS_PATH)
    print(f"Model version hash: {model_hash}")

    df = pd.read_csv(PAIRS_PATH)
    records = build_records(df, model_hash)
    print(f"Prepared {len(records)} transitions for submission.")

    submit_batch(records)


if __name__ == "__main__":
    main()