"""Fit the deployed models on all patients and save their parameters.

    python -m alzmarkov.train            (from the Models/ folder)

Writes artifacts/model.json. Inference (`alzmarkov.forecast`) reads only that
file, so the web app and the hardware export never retrain or touch ADNI data.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import numpy as np

from .config import ARTIFACTS_DIR, MODEL_PATH, STATES
from .data import build_pairs, load_visits
from .evaluate import CLINICAL
from .models import CTMC_TRANSITIONS, LogisticTransition, MarkovCTMC


def _ctmc_dict(model: MarkovCTMC):
    alpha, beta = model._unpack(model.theta_)
    out = {
        "transitions": [[STATES[r], STATES[s]] for r, s in CTMC_TRANSITIONS],
        "log_intensity_intercepts": alpha.tolist(),
        "covariates": model.covariates,
        "log_intensity_slopes": beta.tolist(),
        "converged": model.converged_,
        "time_unit": "years",
    }
    if model.prep_:
        out["impute_medians"] = model.prep_.median_.tolist()
        out["means"] = model.prep_.mean_.tolist()
        out["stds"] = model.prep_.std_.tolist()
    return out


def _logistic_dict(model: LogisticTransition):
    raw = model.raw_feature_parameters()
    return {
        "classes": STATES,
        "features": model.feature_names(),
        "weights": raw["weights"].tolist(),   # act on raw (unscaled) features
        "biases": raw["biases"].tolist(),
        "impute_medians": raw["impute_medians"].tolist(),
        "time_unit": "years",
    }


def main():
    pairs = build_pairs(load_visits())
    print(f"training on {len(pairs)} pairs from {pairs['RID'].nunique()} patients")

    baseline = MarkovCTMC().fit(pairs)
    adjusted = MarkovCTMC(CLINICAL).fit(pairs)
    logistic = LogisticTransition(CLINICAL).fit(pairs)
    print("CTMC converged:", baseline.converged_, "| CTMC + covariates converged:", adjusted.converged_)

    # medians of each covariate: the default values shown in the web form
    defaults = {c: float(np.nanmedian(pairs[c])) for c in CLINICAL}

    payload = {
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "training": {"pairs": len(pairs), "patients": int(pairs["RID"].nunique())},
        "states": STATES,
        "covariates": CLINICAL,
        "covariate_defaults": defaults,
        "ctmc_baseline": _ctmc_dict(baseline),
        "ctmc_covariates": _ctmc_dict(adjusted),
        "logistic": _logistic_dict(logistic),
    }
    body = json.dumps(payload, indent=2, sort_keys=True)
    payload["sha256"] = hashlib.sha256(body.encode()).hexdigest()   # model version id

    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    MODEL_PATH.write_text(json.dumps(payload, indent=2))
    print(f"written: {MODEL_PATH}  (version {payload['sha256'][:12]})")


if __name__ == "__main__":
    main()
