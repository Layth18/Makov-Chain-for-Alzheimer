"""Tests for the alzmarkov package. Synthetic data only: no ADNI files needed.

    python -m pytest tests          (from the Models/ folder)
"""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy.linalg import expm
from scipy.optimize import approx_fprime

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from alzmarkov.config import MODEL_PATH, STATES  # noqa: E402
from alzmarkov.data import build_pairs, carry_forward, patient_folds  # noqa: E402
from alzmarkov.models import (  # noqa: E402
    LogisticTransition, MarkovCTMC, _CovariatePrep, _years, expm_batch,
)

TRUE_Q = np.array([[-0.10, 0.09, 0.01],
                   [0.03, -0.23, 0.20],
                   [0.00, 0.02, -0.02]])


@pytest.fixture(scope="module")
def synthetic_visits():
    """Patients simulated from a known CTMC, visited at irregular intervals."""
    rng = np.random.default_rng(0)
    rows = []
    for rid in range(2000):
        state, month = rng.integers(0, 3), 0.0
        mmse = rng.normal(27, 2)
        for _ in range(rng.integers(2, 7)):
            rows.append({"RID": rid, "V_MONTH": month, "DX": STATES[state],
                         "AGE": 70 + month / 12, "FEMALE": rid % 2, "PTEDUCAT": 16, "APOE4": rid % 3,
                         "MMSE": mmse - 2 * state + rng.normal(0, 1), "CDRSB": state * 2.0, "FAQ": state * 3.0,
                         "HIPPO_Z": -0.8 * state + rng.normal(0, 0.5)})
            gap = rng.choice([6, 12, 24, 36])
            P = expm(TRUE_Q * gap / 12)
            state = rng.choice(3, p=P[state])
            month += gap
    return pd.DataFrame(rows)


# ---- matrix exponential ------------------------------------------------------

def test_expm_batch_matches_scipy_one_matrix_at_a_time():
    # Mixed scales in one batch: the case where scipy 1.18's batched expm is wrong.
    rng = np.random.default_rng(1)
    q = np.exp(rng.uniform(-8, 4, size=(500, 5)))
    A = MarkovCTMC._generator(q) * rng.uniform(0.25, 10, size=(500, 1, 1))
    reference = np.stack([expm(a) for a in A])
    assert np.abs(expm_batch(A) - reference).max() < 1e-10


def test_ctmc_gradient_matches_finite_differences(synthetic_visits):
    pairs = build_pairs(synthetic_visits).iloc[:200]
    model = MarkovCTMC(["MMSE", "HIPPO_Z"])
    model.prep_ = _CovariatePrep(model.covariates).fit(pairs)
    args = (model._design(pairs), _years(pairs), pairs["FROM"].to_numpy(), pairs["TO"].to_numpy())
    theta = np.random.default_rng(2).normal(-1, 0.3, size=15)
    _, grad = model._objective(theta, *args)
    numeric = approx_fprime(theta, lambda t: model._objective(t, *args)[0], 1e-6)
    assert np.allclose(grad, numeric, rtol=1e-3, atol=1e-3)


def test_ctmc_recovers_known_generator(synthetic_visits):
    model = MarkovCTMC().fit(build_pairs(synthetic_visits))
    Q = model.generator()[0]
    assert model.converged_
    assert np.allclose(Q, TRUE_Q, atol=0.03)


def test_ctmc_probabilities_are_valid(synthetic_visits):
    pairs = build_pairs(synthetic_visits)
    P = MarkovCTMC(["MMSE"]).fit(pairs).predict_proba(pairs)
    assert np.allclose(P.sum(axis=1), 1) and (P >= 0).all()


# ---- data handling: no peeking at the future ---------------------------------

def test_carry_forward_never_uses_later_values():
    visits = pd.DataFrame({
        "RID": [1, 1, 1, 1], "V_MONTH": [0, 6, 12, 48], "DX": ["CN"] * 4,
        "MMSE": [np.nan, 28, np.nan, np.nan], "CDRSB": np.nan, "FAQ": np.nan, "HIPPO_Z": np.nan,
        "FEMALE": 1, "PTEDUCAT": 16, "APOE4": 0,
    })
    out = carry_forward(visits, max_gap_months=24)
    assert np.isnan(out["MMSE"].iloc[0])     # nothing earlier to carry: stays missing
    assert out["MMSE"].iloc[2] == 28         # carried 6 months forward
    assert np.isnan(out["MMSE"].iloc[3])     # 42 months old: too stale


def test_pairs_take_covariates_from_the_start_visit():
    visits = pd.DataFrame({
        "RID": [1, 1], "V_MONTH": [0, 12], "DX": ["MCI", "AD"], "MMSE": [26, 19],
        "CDRSB": np.nan, "FAQ": np.nan, "HIPPO_Z": np.nan, "FEMALE": 0, "PTEDUCAT": 12, "APOE4": 1,
    })
    pair = build_pairs(visits).iloc[0]
    assert (pair["FROM"], pair["TO"], pair["MMSE"], pair["DELTA_MONTHS"]) == (1, 2, 26, 12)


def test_folds_never_share_a_patient(synthetic_visits):
    pairs = build_pairs(synthetic_visits)
    for train, test in patient_folds(pairs):
        assert not set(pairs["RID"].iloc[train]) & set(pairs["RID"].iloc[test])


# ---- logistic regression export ----------------------------------------------

def test_folded_logistic_parameters_reproduce_sklearn(synthetic_visits):
    pairs = build_pairs(synthetic_visits)
    covs = ["AGE", "MMSE", "CDRSB", "HIPPO_Z"]
    model = LogisticTransition(covs).fit(pairs)
    raw = model.raw_feature_parameters()
    F = model.features(pairs)
    F = np.where(np.isnan(F), raw["impute_medians"], F)
    Z = F @ raw["weights"].T + raw["biases"]
    P = np.exp(Z - Z.max(axis=1, keepdims=True))
    P /= P.sum(axis=1, keepdims=True)
    assert np.allclose(P, model.predict_proba(pairs), atol=1e-9)


# ---- deployed artifact + web API (skipped without a trained model) ------------

needs_model = pytest.mark.skipif(not MODEL_PATH.exists(), reason="run `python -m alzmarkov.train` first")


@needs_model
def test_forecaster_matrices_are_stochastic():
    from alzmarkov.forecast import Forecaster
    f = Forecaster.load()
    for model in ("ctmc", "logistic"):
        P = f.adjusted(24, {"MMSE": 25}, model)
        assert np.allclose(P.sum(axis=1), 1)
    assert np.allclose(f.adjusted(0, {}, "ctmc"), np.eye(3))
    assert np.allclose(f.baseline(0), np.eye(3))


@needs_model
def test_fixed_point_matches_float_model():
    from alzmarkov.forecast import Forecaster
    from alzmarkov.hardware import ONE_P, HardwareParams, ctmc_fixed, inputs_to_fixed, test_profiles
    model = json.loads(MODEL_PATH.read_text())
    params, forecaster = HardwareParams(model), Forecaster(model)
    for covariates, months in test_profiles(forecaster, n_random=40, seed=1):
        P, _ = ctmc_fixed(params, *inputs_to_fixed(params, covariates, months))
        reference = forecaster.adjusted(months, covariates, "ctmc")
        assert np.abs(np.array(P) / ONE_P - reference).max() < 5e-4


@needs_model
@pytest.mark.skipif(not __import__("shutil").which("iverilog"), reason="Icarus Verilog not installed")
def test_rtl_is_bit_exact():
    from alzmarkov import hardware
    from alzmarkov.simulate import run_simulation
    hardware.main()                       # golden vectors from the current model
    output = run_simulation()
    assert "PASS" in output.splitlines(), output


@needs_model
def test_web_api():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "web"))
    from app import app
    client = app.test_client()

    assert client.get("/").status_code == 200
    base = client.get("/api/baseline-matrix?months=24").get_json()
    assert [r["state"] for r in base["rows"]] == STATES

    ok = client.post("/api/forecast", json={"delta_months": 24, "mmse": 26, "hippocampus_z": -1.2,
                                            "current_state": "MCI", "model": "ctmc", "faq": ""})
    body = ok.get_json()
    assert ok.status_code == 200 and body["selected_state"] == "MCI"
    assert abs(sum(body["rows"][1]["values"]) - 100) < 0.1

    assert client.post("/api/forecast", json={"delta_months": 24, "mmse": 45}).status_code == 400
    assert client.post("/api/forecast", json={"mmse": 25}).status_code == 400
    assert client.post("/api/forecast", data="not json").status_code == 400
    assert client.post("/api/forecast", json={"delta_months": 12, "model": "x"}).status_code == 400
    assert json.loads(client.get("/api/baseline-matrix?months=-1").data)["error"]
