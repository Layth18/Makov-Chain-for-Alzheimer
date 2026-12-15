"""Clinic station web pages (Flask blueprint mounted at /clinic).

A doctor signs in with the username and password issued by the clinic's Fabric
CA. The enrolment certificate and private key stay in this server's memory for
the session only (never in the cookie, never on disk); every ledger write is
signed with them, so each record on the ledger names the doctor who made it.
"""

from __future__ import annotations

import secrets
import threading
import time
from functools import wraps

import psycopg

from flask import (Blueprint, abort, flash, g, redirect, render_template, request, session,
                   url_for)

from alzmarkov.chip import CLOCK_MHZ, get_chip
from alzmarkov.forecast import Forecaster

from . import fabric, records
from .config import SESSION_HOURS, ConfigError, hash_salt
from .db import connect
from .fabric import LedgerError
from .service import STATES, ClinicError, Station

HORIZONS = [6, 12, 24, 36]


class _Sessions:
    """Signed-in doctors: token -> identity, kept in memory only."""

    def __init__(self):
        self._data, self._lock = {}, threading.Lock()

    def create(self, username, identity) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._data[token] = {"username": username, "identity": identity,
                                 "expires": time.time() + SESSION_HOURS * 3600}
        return token

    def get(self, token):
        with self._lock:
            entry = self._data.get(token)
            if entry and entry["expires"] < time.time():
                del self._data[token]
                entry = None
            return entry

    def drop(self, token):
        with self._lock:
            self._data.pop(token, None)


def create_blueprint(forecaster: Forecaster | None = None, ledger=fabric, chip=None) -> Blueprint:
    bp = Blueprint("clinic", __name__, template_folder="templates", static_folder="static",
                   static_url_path="/clinic-static")
    forecaster = forecaster or Forecaster.load()
    chip = chip or get_chip(forecaster)
    sessions = _Sessions()

    # ---- per-request helpers ------------------------------------------------------
    def station() -> Station:
        if "station" not in g:
            g.clinic_conn = connect()
            g.station = Station(g.clinic_conn, hash_salt(), forecaster, chip, ledger)
        return g.station

    @bp.teardown_app_request
    def _close(_exc):
        conn = g.pop("clinic_conn", None)
        if conn is not None:
            conn.close()

    def current():
        token = session.get("clinic_token")
        return sessions.get(token) if token else None

    def login_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            g.doctor = current()
            if g.doctor is None:
                return redirect(url_for("clinic.login", next=request.path))
            return view(*args, **kwargs)
        return wrapper

    @bp.before_request
    def _csrf():
        if request.method == "POST":
            sent = request.form.get("csrf_token", "")
            if not sent or not secrets.compare_digest(sent, session.get("clinic_csrf", "")):
                abort(400, "form expired, reload the page")

    @bp.context_processor
    def _inject():
        if "clinic_csrf" not in session:
            session["clinic_csrf"] = secrets.token_urlsafe(24)
        return {"csrf_token": session["clinic_csrf"], "doctor": getattr(g, "doctor", None),
                "model_version": forecaster.version, "states": STATES}

    @bp.errorhandler(ConfigError)
    def _not_configured(exc):
        return render_template("clinic/error.html", title="Clinic station not configured", message=str(exc)), 503

    @bp.errorhandler(psycopg.OperationalError)
    def _db_down(exc):
        return render_template("clinic/error.html", title="Patient database unreachable",
                               message="The clinic database did not answer. Check that PostgreSQL is running."), 503

    @bp.app_template_filter("pct")
    def _pct(value):
        return "" if value is None else f"{100 * float(value):.1f}%"

    # ---- sign in / out ------------------------------------------------------------
    @bp.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            try:
                identity = ledger.enroll(username, password)
                if identity.get("role") != "doctor":
                    raise LedgerError("this account is not a doctor account")
                station().doctor_signed_in(identity["enrollmentId"], identity["certificate"])
            except LedgerError as exc:
                error = str(exc)
            except Exception as exc:          # database unreachable, etc.
                error = f"clinic station error: {exc.__class__.__name__}"
            else:
                session.clear()
                session["clinic_token"] = sessions.create(identity["enrollmentId"], identity)
                target = request.args.get("next", "")
                return redirect(target if target.startswith("/clinic") else url_for("clinic.patients"))
        return render_template("clinic/login.html", error=error), (401 if error else 200)

    @bp.route("/logout", methods=["POST"])
    def logout():
        token = session.pop("clinic_token", None)
        if token:
            sessions.drop(token)
        return redirect(url_for("clinic.login"))

    # ---- patients -----------------------------------------------------------------
    @bp.route("/")
    @login_required
    def patients():
        query = request.args.get("q", "")
        return render_template("clinic/patients.html", patients=station().list_patients(query), query=query)

    @bp.route("/patients/new", methods=["GET", "POST"])
    @login_required
    def new_patient():
        form = request.form if request.method == "POST" else {}
        if request.method == "POST":
            try:
                pid = station().create_patient(
                    g.doctor["username"], form.get("code"), form.get("full_name"), form.get("birth_date"),
                    form.get("female"), form.get("education_years"), form.get("apoe4"), form.get("enrolled_on"))
            except ClinicError as exc:
                flash(str(exc), "error")
            else:
                flash("Patient created. Record the baseline visit below.", "ok")
                return redirect(url_for("clinic.patient", patient_id=pid))
        return render_template("clinic/new_patient.html", form=form)

    @bp.route("/patients/<int:patient_id>")
    @login_required
    def patient(patient_id):
        st = station()
        try:
            p = st.patient(patient_id)
        except ClinicError:
            abort(404)
        visits = st.visits(patient_id)
        forecasts = st.recent_forecasts(patient_id, limit=len(HORIZONS))
        latest = visits[-1] if visits else None
        if latest is not None:
            forecasts = [f for f in forecasts if f["visit_id"] == latest["id"]]
        imputed = [k for k, v in records.covariates(p, latest).items() if v is None] if latest else []
        return render_template(
            "clinic/patient.html", patient=p, visits=visits, latest=latest,
            forecasts=sorted(forecasts, key=lambda f: float(f["horizon_months"])),
            imputed=imputed, horizons=HORIZONS, clock_mhz=CLOCK_MHZ,
            patient_hash=records.patient_hash(st.salt, p["code"]),
            unanchored=sum(v["ledger_status"] != "recorded" for v in visits),
            verify=session.pop("clinic_verify", None), form=session.pop("clinic_visit_form", {}))

    @bp.route("/patients/<int:patient_id>/visits", methods=["POST"])
    @login_required
    def add_visit(patient_id):
        form = request.form
        try:
            result = station().add_visit(
                g.doctor["identity"], g.doctor["username"], patient_id, form.get("visit_date"),
                form.get("diagnosis"), form.get("mmse"), form.get("cdrsb"), form.get("faq"),
                form.get("hippo_z"), form.get("notes"))
        except ClinicError as exc:
            flash(str(exc), "error")
            session["clinic_visit_form"] = {k: v for k, v in form.items() if k != "csrf_token"}
            return redirect(url_for("clinic.patient", patient_id=patient_id) + "#new-visit")
        failed = [r for r in result["ledger"] if not r["ok"]]
        if failed:
            flash(f"Visit saved in the database, but not yet on the ledger: {failed[0]['error']}. "
                  "Use “Send to ledger” once the network is back.", "warn")
        else:
            tx = result["ledger"][-1]["tx_id"] if result["ledger"] else "?"
            flash(f"Visit saved and anchored on the ledger (transaction {tx[:12]}…).", "ok")
        return redirect(url_for("clinic.patient", patient_id=patient_id))

    @bp.route("/patients/<int:patient_id>/anchor", methods=["POST"])
    @login_required
    def anchor(patient_id):
        results = station().anchor_pending(g.doctor["identity"], patient_id)
        failed = [r for r in results if not r["ok"]]
        if failed:
            flash(f"Ledger: {failed[0]['error']}", "error")
        else:
            flash(f"{len(results)} visit(s) anchored on the ledger.", "ok")
        return redirect(url_for("clinic.patient", patient_id=patient_id))

    @bp.route("/patients/<int:patient_id>/forecast", methods=["POST"])
    @login_required
    def forecast(patient_id):
        try:
            result = station().forecast(g.doctor["username"], patient_id, HORIZONS)
        except ClinicError as exc:
            flash(str(exc), "error")
        else:
            if result["fallback_reason"]:
                flash(f"Accelerator unavailable ({result['fallback_reason']}); computed in software.", "warn")
        return redirect(url_for("clinic.patient", patient_id=patient_id) + "#forecast")

    @bp.route("/visits/<int:visit_id>/verify", methods=["POST"])
    @login_required
    def verify(visit_id):
        patient_id = request.form.get("patient_id", type=int)
        try:
            session["clinic_verify"] = station().verify(g.doctor["identity"], visit_id)
        except (ClinicError, LedgerError) as exc:
            flash(f"Verification failed: {exc}", "error")
        return redirect(url_for("clinic.patient", patient_id=patient_id) + f"#visit-{visit_id}")

    return bp
