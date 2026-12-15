"""Loading visit-level ADNI data and turning it into transition pairs.

The R pipeline (Dataset/run_pipeline.R) exports one row per (patient, visit)
with the diagnosis and the raw covariates measured at that visit. It does no
imputation: missing values stay missing so that every imputation statistic can
be learned on training patients only (see `alzmarkov.models`).

A transition pair links visit k of a patient to visit k+1. Only information
available at visit k is attached to the pair, so a pair never sees the future.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold

from .config import STATES, VISITS_PATH

STATE_INDEX = {s: i for i, s in enumerate(STATES)}

# Covariates read from the visit table. Any of them may be missing at a visit.
COVARIATES = [
    "AGE", "FEMALE", "PTEDUCAT", "APOE4",
    "MMSE", "CDRSB", "FAQ",
    "HIPPO_Z",  # (left+right hippocampus)/ICV, z-score vs CN of the same FreeSurfer release
]


def load_visits(path=VISITS_PATH) -> pd.DataFrame:
    df = pd.read_csv(path)
    df = df[df["DX"].isin(STATES)].copy()
    df = df.sort_values(["RID", "V_MONTH"]).drop_duplicates(["RID", "V_MONTH"])
    for col in COVARIATES:
        if col not in df.columns:
            df[col] = np.nan
    return df.reset_index(drop=True)


def carry_forward(visits: pd.DataFrame, max_gap_months: float = 24.0) -> pd.DataFrame:
    """Last observation carried forward, within a patient, for at most `max_gap_months`.

    Only past values are used, never later ones, so a pair built afterwards
    still contains only what was known at its start visit.
    """
    out = visits.sort_values(["RID", "V_MONTH"]).copy()
    for col in ["MMSE", "CDRSB", "FAQ", "HIPPO_Z"]:
        observed_at = out["V_MONTH"].where(out[col].notna())
        last_time = observed_at.groupby(out["RID"]).ffill()
        filled = out[col].groupby(out["RID"]).ffill()
        too_old = (out["V_MONTH"] - last_time) > max_gap_months
        out[col] = filled.mask(too_old)
    # Time-invariant patient attributes: any value recorded for the patient.
    for col in ["FEMALE", "PTEDUCAT", "APOE4"]:
        out[col] = out.groupby("RID")[col].transform(lambda s: s.ffill().bfill())
    return out


def build_pairs(visits: pd.DataFrame) -> pd.DataFrame:
    """Consecutive-visit pairs: covariates from the start visit, state at the next one."""
    v = carry_forward(visits)
    g = v.groupby("RID")
    v["NEXT_DX"] = g["DX"].shift(-1)
    v["NEXT_V_MONTH"] = g["V_MONTH"].shift(-1)
    pairs = v.dropna(subset=["NEXT_DX"]).copy()
    pairs["DELTA_MONTHS"] = pairs["NEXT_V_MONTH"] - pairs["V_MONTH"]
    pairs = pairs[pairs["DELTA_MONTHS"] > 0]
    pairs["FROM"] = pairs["DX"].map(STATE_INDEX).astype(int)
    pairs["TO"] = pairs["NEXT_DX"].map(STATE_INDEX).astype(int)
    return pairs.reset_index(drop=True)


def patient_folds(pairs: pd.DataFrame, n_splits: int = 5):
    """Cross-validation folds that never put the same patient in train and test."""
    return list(GroupKFold(n_splits=n_splits).split(pairs, groups=pairs["RID"]))
