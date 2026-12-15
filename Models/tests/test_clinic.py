"""Tests for the clinic station. Mock data only.

    python -m pytest tests/test_clinic.py         (from Models/)

* fingerprints and the chip backend need nothing (the chip test needs iverilog)
* the service and web tests need a PostgreSQL server: they use DATABASE_URL
  (Models/clinic/.env) and work in a throw-away schema, dropped afterwards.
  They are skipped when no database is reachable.
The Fabric ledger is replaced by an in-memory stand-in with the chaincode's rules.
"""

import secrets
import shutil
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from alzmarkov.chip import ChipError, get_chip  # noqa: E402
from alzmarkov.forecast import Forecaster  # noqa: E402
from clinic import records  # noqa: E402
from clinic.fabric import LedgerError  # noqa: E402

SALT = b"mock-salt-for-tests-only"
FORECASTER = Forecaster.load()

PATIENT = {"code": "MOCK-T1", "female": True, "education_years": 14, "apoe4": 1}
VISIT = {"visit_date": date(2025, 3, 1), "v_month": 6.01, "diagnosis": "MCI", "age": 71.4, "mmse": 27,
         "cdrsb": 1.5, "faq": 3, "hippo_z": -0.85, "notes": "", "doctor": "dr.mock"}


# ---- fingerprints -----------------------------------------------------------------

def test_record_hash_covers_every_clinical_value():
    base = records.record_hash(SALT, PATIENT, VISIT)
    assert len(base) == 64
    for key, value in [("mmse", 26), ("cdrsb", 2.0), ("diagnosis", "AD"), ("hippo_z", -0.86),
                       ("notes", "x"), ("doctor", "dr.other"), ("visit_date", date(2025, 3, 2))]:
        assert records.record_hash(SALT, PATIENT, {**VISIT, key: value}) != base, key
    assert records.record_hash(SALT, {**PATIENT, "apoe4": None}, VISIT) != base
    assert records.record_hash(b"another-salt-value", PATIENT, VISIT) != base


def test_record_hash_is_the_same_for_database_types():
    # values as they come back from PostgreSQL (NUMERIC -> Decimal)
    from_db = {**VISIT, "v_month": Decimal("6.01"), "age": Decimal("71.4"), "cdrsb": Decimal("1.5"),
               "hippo_z": Decimal("-0.85")}
    assert records.record_hash(SALT, PATIENT, from_db) == records.record_hash(SALT, PATIENT, VISIT)


def test_patient_hash_and_time_helpers():
    assert records.patient_hash(SALT, "MOCK-1") != records.patient_hash(SALT, "MOCK-2")
    assert records.months_between(date(2024, 1, 1), date(2025, 1, 1)) == pytest.approx(12, abs=0.05)
    assert records.age_at(date(1950, 6, 1), date(2025, 6, 1)) == 75.0


# ---- chip -----------------------------------------------------------------------

@pytest.mark.skipif(not shutil.which("iverilog"), reason="Icarus Verilog not installed")
def test_simulated_chip_matches_the_model():
    chip = get_chip(FORECASTER)
    covariates = records.covariates(PATIENT, VISIT)
    results = chip.forecast_many([(covariates, 6), (covariates, 24)])
    for months, r in zip((6, 24), results):
        assert np.abs(r.matrix - FORECASTER.adjusted(months, covariates, "ctmc")).max() < 1e-4
        assert r.model_id == FORECASTER.version[:8]
        assert 200 < r.cycles < 400 and r.backend == "fpga-simulation"
    with pytest.raises(ChipError):
        chip.forecast(covariates, 500)


# ---- ledger stand-in ------------------------------------------------------------------

class FakeLedger:
    """Applies the chaincode's RecordVisit rules in memory."""

    def __init__(self):
        self.visits, self.down, self.tx = {}, False, 0

    def record_visit(self, identity, v):
        if self.down:
            raise LedgerError("the Fabric network is not reachable (is it running?)")
        if identity.get("role") != "doctor":
            raise LedgerError('Identity role "none" is not allowed to record: need doctor')
        mine = sorted(m for (h, m) in self.visits if h == v["patientHash"])
        if (v["patientHash"], v["vMonth"]) in self.visits:
            raise LedgerError("Visit already recorded for this patient")
        if (v["previousVMonth"] is None) != (not mine) or (mine and mine[-1] != v["previousVMonth"]):
            raise LedgerError("previousVMonth must be the latest visit recorded for this patient")
        self.tx += 1
        record = {**v, "txId": f"tx{self.tx:04d}", "recordedByUser": identity["enrollmentId"],
                  "timestamp": "2026-12-15T10:00:00Z"}
        self.visits[(v["patientHash"], v["vMonth"])] = record
        return {"visit": record, "transition": None}

    def verify_visit(self, identity, patient_hash, v_month, record_hash):
        stored = self.visits.get((patient_hash, v_month))
        if not stored:
            raise LedgerError("No visit found")
        return {"match": stored["recordHash"] == record_hash, "stored": stored["recordHash"],
                "recordedByUser": stored["recordedByUser"], "txId": stored["txId"], "timestamp": stored["timestamp"]}

    def enroll(self, username, password):
        if password != "mock-password":
            raise LedgerError("wrong username or password")
        return {"mspId": "Org1MSP", "certificate": "MOCK CERT", "privateKey": "MOCK KEY",
                "enrollmentId": username, "role": "nurse" if username.startswith("nurse") else "doctor"}


class NoChip:
    def forecast(self, *_):
        raise ChipError("no simulator")

    forecast_many = forecast


DOCTOR = {"enrollmentId": "dr.mock", "role": "doctor"}


# ---- database -----------------------------------------------------------------------

@pytest.fixture
def conn():
    psycopg = pytest.importorskip("psycopg")
    from clinic.config import ConfigError
    from clinic.db import connect, init_schema
    schema = f"test_{secrets.token_hex(4)}"
    try:
        admin = connect()
    except (ConfigError, psycopg.OperationalError) as exc:
        pytest.skip(f"no PostgreSQL for the clinic tests: {exc}")
    admin.execute(f"CREATE SCHEMA {schema}")
    admin.commit()
    from clinic.config import database_url
    c = psycopg.connect(database_url(), row_factory=psycopg.rows.dict_row, options=f"-c search_path={schema}")
    init_schema(c)
    yield c
    c.close()
    admin.execute(f"DROP SCHEMA {schema} CASCADE")
    admin.commit()
    admin.close()


@pytest.fixture
def station(conn):
    from clinic.service import Station
    st = Station(conn, SALT, FORECASTER, NoChip(), FakeLedger())
    st.doctor_signed_in("dr.mock", "MOCK CERT")
    return st


def new_patient(st, code="MOCK-0001", enrolled=None):
    enrolled = enrolled or date.today() - timedelta(days=800)
    return st.create_patient("dr.mock", code, "Mock Patient", enrolled - timedelta(days=int(70 * 365.25)),
                             "1", "14", "1", enrolled)


def test_visits_are_saved_fingerprinted_and_chained_on_the_ledger(station):
    from clinic.service import ClinicError
    pid = new_patient(station)
    start = station.patient(pid)["enrolled_on"]
    first = station.add_visit(DOCTOR, "dr.mock", pid, start, "MCI", 28, 1.5, 3, -0.5)
    second = station.add_visit(DOCTOR, "dr.mock", pid, start + timedelta(days=365), "AD", 22, 4.5, 12, -1.9)
    assert first["predicted_probability"] is None
    assert 0 < second["predicted_probability"] < 1
    visits = station.visits(pid)
    assert [v["ledger_status"] for v in visits] == ["recorded", "recorded"]
    assert float(visits[1]["v_month"]) == pytest.approx(11.99, abs=0.02)
    assert visits[1]["age"] == Decimal("71.0") or 70 <= float(visits[1]["age"]) <= 72
    chain = station.ledger.visits
    assert sorted(v["previousVMonth"] is None for v in chain.values()) == [False, True]

    for bad in [dict(visit_date=start + timedelta(days=100)),                 # before the last visit
                dict(visit_date=date.today() + timedelta(days=1)),            # in the future
                dict(diagnosis="Dementia"), dict(mmse=31), dict(cdrsb=1.25), dict(hippo_z=9)]:
        args = {"visit_date": date.today(), "diagnosis": "AD", **bad}
        with pytest.raises(ClinicError):
            station.add_visit(DOCTOR, "dr.mock", pid, args["visit_date"], args["diagnosis"],
                              bad.get("mmse"), bad.get("cdrsb"), None, bad.get("hippo_z"))
    assert len(station.visits(pid)) == 2


def test_visits_wait_for_the_ledger_and_are_anchored_in_order(station):
    pid = new_patient(station)
    start = station.patient(pid)["enrolled_on"]
    station.ledger.down = True
    station.add_visit(DOCTOR, "dr.mock", pid, start, "CN", 29, 0, 0, 0.3)
    station.add_visit(DOCTOR, "dr.mock", pid, start + timedelta(days=200), "MCI", 27, 1, 2, -0.4)
    assert [v["ledger_status"] for v in station.visits(pid)] == ["failed", "pending"]

    station.ledger.down = False
    results = station.anchor_pending(DOCTOR, pid)
    assert [r["ok"] for r in results] == [True, True]
    assert [v["ledger_status"] for v in station.visits(pid)] == ["recorded", "recorded"]
    assert station.anchor_pending(DOCTOR, pid) == []


def test_a_visit_already_on_the_ledger_is_accepted_only_if_it_matches(station):
    pid = new_patient(station)
    start = station.patient(pid)["enrolled_on"]
    station.add_visit(DOCTOR, "dr.mock", pid, start, "CN", 29, 0, 0, 0.3)
    # the database lost the ledger status after a successful submission
    station.conn.execute("UPDATE visits SET ledger_status = 'pending', ledger_tx_id = NULL")
    station.conn.commit()
    assert station.anchor_pending(DOCTOR, pid)[0]["ok"]
    # ... but a different record under the same key is refused
    station.conn.execute("UPDATE visits SET ledger_status = 'pending', record_hash = %s", ("0" * 64,))
    station.conn.commit()
    assert "different record" in station.anchor_pending(DOCTOR, pid)[0]["error"]


def test_verify_detects_a_record_edited_in_the_database(station):
    pid = new_patient(station)
    start = station.patient(pid)["enrolled_on"]
    station.add_visit(DOCTOR, "dr.mock", pid, start, "MCI", 27, 1, 2, -0.4)
    vid = station.visits(pid)[0]["id"]
    good = station.verify(DOCTOR, vid)
    assert good["match"] and good["database_consistent"] and good["recorded_by"] == "dr.mock"

    station.conn.execute("UPDATE visits SET mmse = 30 WHERE id = %s", (vid,))
    station.conn.commit()
    bad = station.verify(DOCTOR, vid)
    assert not bad["match"] and not bad["database_consistent"]


def test_forecast_falls_back_to_software_and_is_stored(station):
    pid = new_patient(station)
    start = station.patient(pid)["enrolled_on"]
    station.add_visit(DOCTOR, "dr.mock", pid, start, "MCI", 27, 1, 2, None)
    result = station.forecast("dr.mock", pid, [6, 24])
    assert result["fallback_reason"] and result["imputed"] == ["HIPPO_Z"]
    for f in result["forecasts"]:
        assert f["backend"] == "software" and sum(f["probabilities"].values()) == pytest.approx(1, abs=1e-6)
    assert len(station.recent_forecasts(pid)) == 2


def test_patient_numbers_are_unique_and_validated(station):
    from clinic.service import ClinicError
    new_patient(station)
    with pytest.raises(ClinicError, match="already exists"):
        new_patient(station)
    with pytest.raises(ClinicError):
        new_patient(station, code="bad code!")


# ---- web --------------------------------------------------------------------------------

@pytest.fixture
def client(conn, monkeypatch):
    from flask import Flask

    import clinic.views as views
    monkeypatch.setattr(views, "connect", lambda: conn)
    monkeypatch.setattr(conn, "close", lambda: None)      # shared with the fixture
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", TESTING=True)
    app.add_url_rule("/", "index", lambda: "console")
    ledger = FakeLedger()
    ledger.LedgerError = LedgerError
    app.register_blueprint(views.create_blueprint(FORECASTER, ledger=ledger, chip=NoChip()), url_prefix="/clinic")
    monkeypatch.setattr(views, "hash_salt", lambda: SALT)
    return app.test_client()


def _csrf(client):
    client.get("/clinic/login")
    with client.session_transaction() as s:
        return s["clinic_csrf"]


def test_web_sign_in_record_and_verify(client, conn):
    assert client.get("/clinic/").status_code == 302                      # sign-in required
    token = _csrf(client)
    assert client.post("/clinic/login", data={"username": "dr.mock", "password": "x"}).status_code == 400  # no CSRF
    assert client.post("/clinic/login", data={"username": "dr.mock", "password": "wrong", "csrf_token": token}).status_code == 401
    assert client.post("/clinic/login", data={"username": "nurse.mock", "password": "mock-password", "csrf_token": token}).status_code == 401
    r = client.post("/clinic/login", data={"username": "dr.mock", "password": "mock-password", "csrf_token": token})
    assert r.status_code == 302
    assert client.get("/clinic/").status_code == 200
    new_token = _csrf(client)
    assert new_token != token                     # the session is renewed at sign-in
    token = new_token

    enrolled = (date.today() - timedelta(days=400)).isoformat()
    r = client.post("/clinic/patients/new", data={
        "csrf_token": token, "code": "MOCK-0100", "full_name": "Mock Patient Web", "birth_date": "1952-04-02",
        "female": "0", "education_years": "12", "apoe4": "", "enrolled_on": enrolled})
    assert r.status_code == 302
    patient_url = r.headers["Location"]
    pid = int(patient_url.rstrip("/").split("/")[-1])

    r = client.post(f"/clinic/patients/{pid}/visits", data={
        "csrf_token": token, "visit_date": enrolled, "diagnosis": "MCI", "mmse": "27", "cdrsb": "1.5",
        "faq": "4", "hippo_z": "-0.7", "notes": "mock"}, follow_redirects=True)
    assert b"anchored on the ledger" in r.data and b"recorded" in r.data

    r = client.post(f"/clinic/patients/{pid}/forecast", data={"csrf_token": token}, follow_redirects=True)
    assert b"12 months" in r.data and b"Computed in software" in r.data

    vid = conn.execute("SELECT id FROM visits WHERE patient_id = %s", (pid,)).fetchone()["id"]
    r = client.post(f"/clinic/visits/{vid}/verify", data={"csrf_token": token, "patient_id": pid}, follow_redirects=True)
    assert b"Visit verified" in r.data

    assert client.get("/clinic/?q=Web").data.count(b"MOCK-0100") == 1
    client.post("/clinic/logout", data={"csrf_token": token})
    assert client.get("/clinic/").status_code == 302
