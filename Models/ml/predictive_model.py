"""Covariate-adjusted Markov model for ADNI disease-state transitions.

This module has no web-framework dependency — it just loads the baseline
empirical matrix, trains the covariate-adjusted logistic regression, and
exposes prediction methods. Import `CovariateMarkovModel` from wherever you
need it (a Flask app, a notebook, a CLI script, tests, etc).
"""

import os
import sys

import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

STATES = ["CN", "MCI", "AD"]


class CovariateMarkovModel:
    """Wraps the baseline empirical matrix plus a covariate-adjusted
    multinomial logistic regression trained on patient transition pairs."""

    def __init__(self, matrix_path, pairs_path):
        # ---- Baseline empirical matrix -------------------------------
        if not os.path.exists(matrix_path):
            print(f"[ERROR] Could not find {matrix_path}")
            sys.exit(1)
        # index_col=0 handles the empty string "" column name for row indices
        self.baseline_matrix = pd.read_csv(matrix_path, index_col=0)

        # ---- Transition pairs + feature prep --------------------------
        if not os.path.exists(pairs_path):
            print(f"[ERROR] Could not find {pairs_path}")
            sys.exit(1)
        df = pd.read_csv(pairs_path)

        model_vars = ["DX", "next_DX", "DELTA_MONTHS", "Hippocampus", "MMSE"]
        df = df.dropna(subset=model_vars).copy()

        state_dummies = pd.get_dummies(df["DX"], prefix="State")
        df = pd.concat([df, state_dummies], axis=1)

        for state in ["State_CN", "State_MCI", "State_AD"]:
            if state not in df.columns:
                df[state] = 0

        self.scaler = StandardScaler()
        df[["Hippocampus_scaled", "MMSE_scaled"]] = self.scaler.fit_transform(
            df[["Hippocampus", "MMSE"]]
        )
        # Column order matches df[["Hippocampus", "MMSE"]] above
        self.hippocampus_mean, self.mmse_mean = self.scaler.mean_
        self.hippocampus_std, self.mmse_std = self.scaler.scale_

        self.x_cols = [
            "State_CN", "State_MCI", "State_AD",
            "DELTA_MONTHS",
            "Hippocampus_scaled", "MMSE_scaled",
        ]
        X = df[self.x_cols]
        y = df["next_DX"]

        print("--> Training covariate model (multinomial logistic regression)...")
        self.model = LogisticRegression(solver="lbfgs", max_iter=1500)
        self.model.fit(X, y)
        print("[SUCCESS] Model trained.")

    def baseline_as_dict(self):
        """Baseline empirical transition matrix, values as percentages (0-100)."""
        states = list(self.baseline_matrix.columns)
        return {
            "states": states,
            "rows": [
                {
                    "state": row_label,
                    "values": [round(float(v) * 100, 2) for v in row.tolist()],
                }
                for row_label, row in zip(
                    self.baseline_matrix.index.tolist(), self.baseline_matrix.to_numpy()
                )
            ],
        }

    def forecast(self, delta_months, hippocampus_z, mmse_raw):
        """Covariate-adjusted transition probabilities for each starting state.

        `mmse_raw` is the doctor-entered raw MMSE score (0-30 scale); it is
        normalized here using the same mean/std the training scaler learned,
        so callers never need to compute a z-score themselves.
        """
        mmse_z = (mmse_raw - self.mmse_mean) / self.mmse_std

        profiles = pd.DataFrame({
            "State_CN":           [1, 0, 0],
            "State_MCI":          [0, 1, 0],
            "State_AD":           [0, 0, 1],
            "DELTA_MONTHS":       [delta_months] * 3,
            "Hippocampus_scaled": [hippocampus_z] * 3,
            "MMSE_scaled":        [mmse_z] * 3,
        })[self.x_cols]

        probabilities = self.model.predict_proba(profiles)
        classes = list(self.model.classes_)
        col_idx = [classes.index(s) for s in STATES]

        rows = []
        for i, start_state in enumerate(STATES):
            values = [round(float(probabilities[i, j]) * 100, 2) for j in col_idx]
            rows.append({"state": start_state, "values": values})

        return {
            "delta_months": delta_months,
            "hippocampus_z": hippocampus_z,
            "mmse_raw": mmse_raw,
            "mmse_z": round(float(mmse_z), 3),
            "states": STATES,
            "rows": rows,
        }