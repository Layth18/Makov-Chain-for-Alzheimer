"""Markov Console: population vs covariate-adjusted transition forecasts.

    python web/app.py            (from the Models/ folder; needs artifacts/model.json,
                                  produced by `python -m alzmarkov.train`)
"""

import math
import sys
from pathlib import Path

from flask import Flask, jsonify, render_template, request

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # make `alzmarkov` importable
from alzmarkov.forecast import Forecaster  # noqa: E402

app = Flask(__name__)
forecaster = Forecaster.load()

# Web form field -> (model covariate, min, max, step of the form input)
FIELDS = {
    "age": ("AGE", 40, 100, 0.1),
    "female": ("FEMALE", 0, 1, 1),
    "education": ("PTEDUCAT", 0, 30, 1),
    "apoe4": ("APOE4", 0, 2, 1),
    "mmse": ("MMSE", 0, 30, 1),
    "cdrsb": ("CDRSB", 0, 18, 0.5),
    "faq": ("FAQ", 0, 30, 1),
    "hippocampus_z": ("HIPPO_Z", -6, 6, 0.1),
}
MAX_MONTHS = 120


def _number(data, key, low, high):
    """Optional number in [low, high]; empty means 'use the training median'."""
    raw = data.get(key)
    if raw is None or raw == "":
        return None
    value = float(raw)
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{key} must be between {low} and {high}")
    return value


@app.route("/")
def index():
    defaults = forecaster.params["covariate_defaults"]
    # training medians, snapped to each input's step so the browser accepts them
    form_defaults = {
        field: round(round(defaults[cov] / step) * step, 1)
        for field, (cov, _, _, step) in FIELDS.items()
    }
    return render_template(
        "index.html",
        states=forecaster.states,
        defaults=form_defaults,
        model_version=forecaster.version[:12],
    )


@app.route("/api/baseline-matrix", methods=["GET"])
def api_baseline_matrix():
    try:
        months = _number(request.args, "months", 0, MAX_MONTHS) or 12.0
    except ValueError as err:
        return jsonify({"error": str(err)}), 400
    table = forecaster.as_table(forecaster.baseline(months))
    table["delta_months"] = months
    return jsonify(table)


@app.route("/api/forecast", methods=["POST"])
def api_forecast():
    data = request.get_json(silent=True) or {}
    try:
        months = _number(data, "delta_months", 0, MAX_MONTHS)
        if months is None:
            raise ValueError("delta_months is required")
        covariates = {cov: _number(data, field, low, high) for field, (cov, low, high, _) in FIELDS.items()}
    except (TypeError, ValueError) as err:
        return jsonify({"error": str(err)}), 400

    model = data.get("model", "ctmc")
    if model not in ("ctmc", "logistic"):
        return jsonify({"error": "model must be 'ctmc' or 'logistic'"}), 400

    current_state = str(data.get("current_state", "ALL")).upper()
    result = forecaster.as_table(forecaster.adjusted(months, covariates, model))
    result.update({
        "delta_months": months,
        "model": model,
        "covariates_used": forecaster.complete(covariates),
        "model_version": forecaster.version,
        "selected_state": current_state if current_state in forecaster.states else "ALL",
    })
    return jsonify(result)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
