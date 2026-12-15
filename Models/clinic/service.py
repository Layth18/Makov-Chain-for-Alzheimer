"""What the clinic station does, independent of the web pages.

    station = Station(conn, salt, forecaster, chip, ledger)
    station.add_visit(identity, doctor, patient_id, ...)   # saves, then anchors on the ledger
    station.forecast(doctor, patient_id, [6, 12, 24])       # runs the accelerator
    station.verify(identity, visit_id)                      # database vs ledger

`ledger` is the clinic.fabric module (or a stand-in with the same functions in tests).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from types import ModuleType

import numpy as np

from alzmarkov.chip import ChipError
from alzmarkov.forecast import Forecaster

from . import records
from .fabric import LedgerError

STATES = ("CN", "MCI", "AD")
CODE_RE = re.compile(r"^[A-Za-z0-9-]{3,32}$")


class ClinicError(ValueError):
    """A request the station refuses (shown to the doctor as is)."""


def _optional(value, low, high, name, integer=False):
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ClinicError(f"{name} must be a number") from None
    if not low <= number <= high or (integer and number != int(number)):
        kind = "a whole number" if integer else "a number"
        raise ClinicError(f"{name} must be {kind} between {low} and {high}")
    return int(number) if integer else number


def _half_up(value, digits):
    """Round like PostgreSQL NUMERIC does, so the stored and the fingerprinted value agree."""
    if value is None:
        return None
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def _date(value, name) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ClinicError(f"{name} must be a date (YYYY-MM-DD)") from None


@dataclass
class Station:
    conn: object
    salt: bytes
    forecaster: Forecaster
    chip: object                 # alzmarkov.chip.SimulatedChip (or a board backend)
    ledger: ModuleType

    # ---- doctors --------------------------------------------------------------
    def doctor_signed_in(self, username: str, certificate: str):
        self.conn.execute(
            """INSERT INTO doctors (username, certificate) VALUES (%s, %s)
               ON CONFLICT (username) DO UPDATE SET certificate = EXCLUDED.certificate, last_login = now()""",
            (username, certificate))
        self.conn.commit()

    # ---- patients ---------------------------------------------------------------
    def list_patients(self, query: str = "") -> list[dict]:
        like = f"%{query.strip()}%"
        return self.conn.execute(
            """SELECT p.*, v.diagnosis AS last_diagnosis, v.visit_date AS last_visit,
                      (SELECT count(*) FROM visits WHERE patient_id = p.id) AS n_visits,
                      (SELECT count(*) FROM visits WHERE patient_id = p.id AND ledger_status <> 'recorded') AS n_unanchored
               FROM patients p
               LEFT JOIN LATERAL (SELECT diagnosis, visit_date FROM visits WHERE patient_id = p.id
                                  ORDER BY v_month DESC LIMIT 1) v ON true
               WHERE p.code ILIKE %s OR p.full_name ILIKE %s
               ORDER BY p.code""", (like, like)).fetchall()

    def patient(self, patient_id: int) -> dict:
        row = self.conn.execute("SELECT * FROM patients WHERE id = %s", (patient_id,)).fetchone()
        if not row:
            raise ClinicError("no such patient")
        return row

    def visits(self, patient_id: int) -> list[dict]:
        return self.conn.execute("SELECT * FROM visits WHERE patient_id = %s ORDER BY v_month",
                                 (patient_id,)).fetchall()

    def create_patient(self, doctor: str, code: str, full_name: str, birth_date, female,
                       education_years, apoe4, enrolled_on) -> int:
        code = (code or "").strip().upper()
        if not CODE_RE.match(code):
            raise ClinicError("patient number: 3 to 32 letters, digits or dashes")
        full_name = (full_name or "").strip()
        if not 2 <= len(full_name) <= 120:
            raise ClinicError("full name is required")
        birth = _date(birth_date, "birth date")
        enrolled = _date(enrolled_on, "enrolment date")
        if not 40 <= records.age_at(birth, enrolled) <= 100:
            raise ClinicError("the model covers patients aged 40 to 100 at enrolment")
        if enrolled > date.today():
            raise ClinicError("enrolment date is in the future")
        if str(female) not in ("0", "1", "True", "False"):
            raise ClinicError("sex is required")
        education = _optional(education_years, 0, 30, "years of education", integer=True)
        if education is None:
            raise ClinicError("years of education is required")
        apoe = _optional(apoe4, 0, 2, "APOE4 copies", integer=True)
        try:
            row = self.conn.execute(
                """INSERT INTO patients (code, full_name, birth_date, female, education_years, apoe4, enrolled_on, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (code, full_name, birth, str(female) in ("1", "True"), education, apoe, enrolled, doctor)).fetchone()
        except Exception as exc:
            self.conn.rollback()
            if "patients_code_key" in str(exc):
                raise ClinicError(f"patient number {code} already exists") from None
            raise
        self.conn.commit()
        return row["id"]

    # ---- visits ---------------------------------------------------------------
    def add_visit(self, identity: dict | None, doctor: str, patient_id: int, visit_date, diagnosis,
                  mmse=None, cdrsb=None, faq=None, hippo_z=None, notes="") -> dict:
        """Save a visit, then anchor it (and any earlier unanchored visit) on the ledger.
        The database row is kept even when the ledger is unreachable: it stays
        'pending' and is anchored by the next anchor_pending()."""
        patient = self.patient(patient_id)
        day = _date(visit_date, "visit date")
        if diagnosis not in STATES:
            raise ClinicError("diagnosis must be CN, MCI or AD")
        if day > date.today():
            raise ClinicError("visit date is in the future")
        if day < patient["enrolled_on"]:
            raise ClinicError("visit date is before enrolment")
        history = self.visits(patient_id)
        previous = history[-1] if history else None
        if previous and day <= previous["visit_date"]:
            raise ClinicError(f"the last recorded visit is on {previous['visit_date']}: visits are added in order")
        notes = (notes or "").strip()
        if len(notes) > 2000:
            raise ClinicError("notes are limited to 2000 characters")

        visit = {
            "visit_date": day,
            "v_month": records.months_between(patient["enrolled_on"], day),
            "diagnosis": diagnosis,
            "age": records.age_at(patient["birth_date"], day),
            "mmse": _optional(mmse, 0, 30, "MMSE", integer=True),
            "cdrsb": _optional(cdrsb, 0, 18, "CDR-SB"),
            "faq": _optional(faq, 0, 30, "FAQ", integer=True),
            "hippo_z": _half_up(_optional(hippo_z, -6, 6, "hippocampus z-score"), 2),
            "notes": notes,
            "doctor": doctor,
        }
        if visit["cdrsb"] is not None and visit["cdrsb"] * 2 != int(visit["cdrsb"] * 2):
            raise ClinicError("CDR-SB goes in steps of 0.5")
        if previous and visit["v_month"] <= float(previous["v_month"]):
            raise ClinicError("visits must be at least a day apart")

        predicted = None
        if previous:
            dt = visit["v_month"] - float(previous["v_month"])
            matrix, _ = self._matrix(records.covariates(patient, previous), dt)
            predicted = round(float(matrix[STATES.index(previous["diagnosis"]), STATES.index(diagnosis)]), 6)

        row = self.conn.execute(
            """INSERT INTO visits (patient_id, visit_date, v_month, diagnosis, age, mmse, cdrsb, faq, hippo_z,
                                   notes, doctor, predicted_probability, model_version, record_hash)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (patient_id, day, visit["v_month"], diagnosis, visit["age"], visit["mmse"], visit["cdrsb"],
             visit["faq"], visit["hippo_z"], notes, doctor, predicted, self.forecaster.version,
             records.record_hash(self.salt, patient, visit))).fetchone()
        self.conn.commit()

        anchored = self.anchor_pending(identity, patient_id) if identity else []
        return {"visit_id": row["id"], "predicted_probability": predicted, "ledger": anchored}

    def anchor_pending(self, identity: dict, patient_id: int) -> list[dict]:
        """Send every visit not yet on the ledger, oldest first. The ledger chains
        visits, so it stops at the first failure."""
        patient = self.patient(patient_id)
        p_hash = records.patient_hash(self.salt, patient["code"])
        results = []
        previous = None
        for visit in self.visits(patient_id):
            if visit["ledger_status"] != "recorded":
                payload = {
                    "patientHash": p_hash,
                    "vMonth": float(visit["v_month"]),
                    "previousVMonth": None if previous is None else float(previous["v_month"]),
                    "diagnosis": visit["diagnosis"],
                    "recordHash": visit["record_hash"],
                    "modelVersion": visit["model_version"].strip(),
                    "predictedProbability": visit["predicted_probability"],
                }
                try:
                    tx_id = self._submit_visit(identity, payload, p_hash)
                except LedgerError as exc:
                    self.conn.execute("UPDATE visits SET ledger_status = 'failed', ledger_error = %s WHERE id = %s",
                                      (str(exc)[:500], visit["id"]))
                    self.conn.commit()
                    results.append({"visit_id": visit["id"], "ok": False, "error": str(exc)})
                    break
                self.conn.execute(
                    """UPDATE visits SET ledger_status = 'recorded', ledger_tx_id = %s, ledger_error = NULL,
                       ledger_at = now() WHERE id = %s""", (tx_id, visit["id"]))
                self.conn.commit()
                results.append({"visit_id": visit["id"], "ok": True, "tx_id": tx_id})
            previous = visit
        return results

    def _submit_visit(self, identity, payload, p_hash) -> str:
        try:
            return self.ledger.record_visit(identity, payload)["visit"]["txId"]
        except LedgerError as exc:
            # Already on the ledger (e.g. the database update was lost after a
            # successful submission): accept it only if the stored fingerprint matches.
            if "already recorded" not in str(exc):
                raise
            check = self.ledger.verify_visit(identity, p_hash, payload["vMonth"], payload["recordHash"])
            if not check.get("match"):
                raise LedgerError("the ledger holds a different record for this visit") from exc
            return check["txId"]

    # ---- forecasts --------------------------------------------------------------
    def _matrix(self, covariates: dict, months: float):
        """3x3 transition matrix from the accelerator; software model if it is unavailable."""
        try:
            result = self.chip.forecast(covariates, months)
            return result.matrix, {"backend": result.backend, "cycles": result.cycles}
        except ChipError:
            return self.forecaster.adjusted(months, covariates, "ctmc"), {"backend": "software", "cycles": None}

    def forecast(self, doctor: str, patient_id: int, horizons: list[float]) -> dict:
        patient = self.patient(patient_id)
        history = self.visits(patient_id)
        if not history:
            raise ClinicError("record a first visit before forecasting")
        if not horizons or any(not 1 <= h <= 120 for h in horizons):
            raise ClinicError("horizons must be between 1 and 120 months")
        latest = history[-1]
        covariates = records.covariates(patient, latest)
        state = STATES.index(latest["diagnosis"])

        try:
            results = self.chip.forecast_many([(covariates, h) for h in horizons])
            rows = [(h, r.matrix, r.backend, r.cycles) for h, r in zip(horizons, results)]
        except ChipError as exc:
            rows = [(h, self.forecaster.adjusted(h, covariates, "ctmc"), "software", None) for h in horizons]
            fallback_reason = str(exc)
        else:
            fallback_reason = None

        out = []
        for h, matrix, backend, cycles in rows:
            probs = {s: float(np.clip(matrix[state, j], 0, 1)) for j, s in enumerate(STATES)}
            self.conn.execute(
                """INSERT INTO forecasts (patient_id, visit_id, horizon_months, from_state, probabilities,
                                          backend, cycles, model_version, doctor)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (patient_id, latest["id"], h, latest["diagnosis"], json.dumps(probs), backend, cycles,
                 self.forecaster.version, doctor))
            out.append({"horizon": h, "probabilities": probs, "backend": backend, "cycles": cycles})
        self.conn.commit()
        imputed = [name for name, value in covariates.items() if value is None]
        return {"from_visit": latest, "forecasts": out, "imputed": imputed, "fallback_reason": fallback_reason}

    def recent_forecasts(self, patient_id: int, limit: int = 8) -> list[dict]:
        return self.conn.execute(
            "SELECT * FROM forecasts WHERE patient_id = %s ORDER BY created_at DESC, horizon_months LIMIT %s",
            (patient_id, limit)).fetchall()

    # ---- verification -----------------------------------------------------------
    def verify(self, identity: dict, visit_id: int) -> dict:
        visit = self.conn.execute("SELECT * FROM visits WHERE id = %s", (visit_id,)).fetchone()
        if not visit:
            raise ClinicError("no such visit")
        patient = self.patient(visit["patient_id"])
        recomputed = records.record_hash(self.salt, patient, visit)
        result = {"visit_id": visit_id, "database_consistent": recomputed == visit["record_hash"]}
        if visit["ledger_status"] != "recorded":
            result.update(on_ledger=False, match=False)
            return result
        chain = self.ledger.verify_visit(identity, records.patient_hash(self.salt, patient["code"]),
                                         float(visit["v_month"]), recomputed)
        result.update(on_ledger=True, match=bool(chain.get("match")), recorded_by=chain.get("recordedByUser"),
                      tx_id=chain.get("txId"), timestamp=chain.get("timestamp"))
        return result
