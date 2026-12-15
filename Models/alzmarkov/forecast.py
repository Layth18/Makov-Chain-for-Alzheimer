"""Inference from artifacts/model.json, with NumPy only (no scikit-learn, no data files).

    f = Forecaster.load()
    f.baseline(months=24)                          # population matrix at 24 months
    f.adjusted(months=24, covariates={"MMSE": 26, "HIPPO_Z": -1.5})

Both return a 3x3 matrix whose row r holds P(state at t+months | state r at t).
Covariates left out (or None) take the training median, like in training.
"""

from __future__ import annotations

import json

import numpy as np

from .config import MODEL_PATH
from .models import expm_batch


class Forecaster:
    def __init__(self, params: dict):
        self.params = params
        self.states = params["states"]
        self.covariates = params["covariates"]
        self.version = params.get("sha256", "unknown")

    @classmethod
    def load(cls, path=MODEL_PATH):
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f))

    # ---- covariate handling -----------------------------------------------
    def complete(self, covariates: dict | None) -> dict:
        """Fill missing covariates with the training medians."""
        covariates = covariates or {}
        out = {}
        for name in self.covariates:
            value = covariates.get(name)
            out[name] = float(self.params["covariate_defaults"][name] if value is None else value)
        return out

    # ---- CTMC ---------------------------------------------------------------
    def _ctmc_matrix(self, block: dict, years: float, covariates: dict) -> np.ndarray:
        idx = {s: i for i, s in enumerate(self.states)}
        eta = np.array(block["log_intensity_intercepts"], dtype=float)
        if block["covariates"]:
            raw = np.array([covariates[c] for c in block["covariates"]])
            raw = np.where(np.isnan(raw), block["impute_medians"], raw)
            x = np.clip((raw - np.array(block["means"])) / np.array(block["stds"]), -5, 5)
            eta = eta + np.array(block["log_intensity_slopes"]) @ x
        q = np.exp(np.minimum(eta, 4.0))
        K = len(self.states)
        Q = np.zeros((K, K))
        for rate, (frm, to) in zip(q, block["transitions"]):
            Q[idx[frm], idx[to]] += rate
            Q[idx[frm], idx[frm]] -= rate
        return expm_batch((Q * years)[None])[0]

    # ---- logistic regression ------------------------------------------------
    def logistic_logits(self, start_state: int, years: float, covariates: dict) -> np.ndarray:
        """The linear layer the FPGA coprocessor implements: z = W f + b."""
        block = self.params["logistic"]
        f = self.logistic_features(start_state, years, covariates)
        return np.array(block["weights"]) @ f + np.array(block["biases"])

    def logistic_features(self, start_state: int, years: float, covariates: dict) -> np.ndarray:
        block = self.params["logistic"]
        onehot = np.eye(len(self.states))[start_state]
        named = {
            "FROM_CN": onehot[0], "FROM_MCI": onehot[1], "FROM_AD": onehot[2],
            "DELTA_YEARS": years,
            "FROM_CN_x_DELTA_YEARS": onehot[0] * years,
            "FROM_MCI_x_DELTA_YEARS": onehot[1] * years,
            **covariates,
        }
        f = np.array([named[name] for name in block["features"]], dtype=float)
        medians = np.array(block["impute_medians"])
        return np.where(np.isnan(f), medians, f)

    def _logistic_matrix(self, years: float, covariates: dict) -> np.ndarray:
        rows = []
        for r in range(len(self.states)):
            z = self.logistic_logits(r, years, covariates)
            e = np.exp(z - z.max())
            rows.append(e / e.sum())
        return np.array(rows)

    # ---- public API ---------------------------------------------------------
    def baseline(self, months: float) -> np.ndarray:
        """Population-level matrix: CTMC without covariates, at the given horizon."""
        return self._ctmc_matrix(self.params["ctmc_baseline"], months / 12.0, {})

    def adjusted(self, months: float, covariates: dict | None = None, model: str = "ctmc") -> np.ndarray:
        cov = self.complete(covariates)
        if model == "ctmc":
            return self._ctmc_matrix(self.params["ctmc_covariates"], months / 12.0, cov)
        if model == "logistic":
            return self._logistic_matrix(months / 12.0, cov)
        raise ValueError(f"unknown model {model!r}: use 'ctmc' or 'logistic'")

    def as_table(self, matrix: np.ndarray) -> dict:
        """The {"states", "rows"} shape the web front end renders, in percent."""
        return {
            "states": self.states,
            "rows": [
                {"state": s, "values": [round(float(v) * 100, 2) for v in row]}
                for s, row in zip(self.states, matrix)
            ],
        }
