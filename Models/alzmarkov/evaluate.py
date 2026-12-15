"""Compare every transition model with 5-fold cross-validation grouped by patient.

    python -m alzmarkov.evaluate            (from the Models/ folder)

Why these metrics: about 91% of visit pairs keep the same diagnosis, so
"predict no change" already reaches ~91% accuracy. Accuracy therefore says
almost nothing here. What matters is how well a model ranks the patients who
*do* change state, and how well-calibrated its probabilities are:

  log_loss / brier         quality of the full probability vector (lower is better)
  change_auc               ranks pairs by P(leaving the current state)
  mci_to_ad_auc            among MCI pairs, ranks by P(AD at the next visit)
  cn_to_impaired_auc       among CN pairs, ranks by P(MCI or AD)
  balanced_accuracy        mean recall over the three next states
"""

from __future__ import annotations

import json

import numpy as np
from sklearn.metrics import (
    accuracy_score, balanced_accuracy_score, f1_score, log_loss, roc_auc_score,
)

from .config import ARTIFACTS_DIR, EVALUATION_PATH, STATES
from .data import build_pairs, load_visits, patient_folds
from .models import (
    EmpiricalDTMC, LogisticTransition, MarkovCTMC, PersistenceModel,
)

CLINICAL = ["AGE", "FEMALE", "PTEDUCAT", "APOE4", "MMSE", "CDRSB", "FAQ", "HIPPO_Z"]


def candidate_models():
    return [
        PersistenceModel(),
        EmpiricalDTMC(),
        LogisticTransition(["HIPPO_Z", "MMSE"], interactions=False,
                           name="Logistic regression, internship features"),
        MarkovCTMC(),
        MarkovCTMC(CLINICAL),
        LogisticTransition(CLINICAL),
    ]


def _auc(y, score):
    return float(roc_auc_score(y, score)) if 0 < y.sum() < len(y) else float("nan")


def score(pairs, P):
    frm, to = pairs["FROM"].to_numpy(), pairs["TO"].to_numpy()
    pred = P.argmax(axis=1)
    onehot = np.eye(len(STATES))[to]
    changed = frm != to
    mci, cn = frm == 1, frm == 0
    return {
        "accuracy": accuracy_score(to, pred),
        "balanced_accuracy": balanced_accuracy_score(to, pred),
        "macro_f1": f1_score(to, pred, average="macro"),
        "log_loss": log_loss(to, np.clip(P, 1e-9, 1), labels=[0, 1, 2]),
        "brier": float(((P - onehot) ** 2).sum(axis=1).mean()),
        "change_auc": _auc(changed, 1 - P[np.arange(len(P)), frm]),
        "change_recall": float((pred[changed] == to[changed]).mean()),
        "mci_to_ad_auc": _auc(to[mci] == 2, P[mci, 2]),
        "cn_to_impaired_auc": _auc(to[cn] > 0, P[cn, 1] + P[cn, 2]),
    }


def cross_validate(pairs, models=None, n_splits=5):
    models = models or candidate_models()
    folds = patient_folds(pairs, n_splits)
    results = {}
    for model in models:
        per_fold = []
        for train_idx, test_idx in folds:
            train, test = pairs.iloc[train_idx], pairs.iloc[test_idx]
            model.fit(train)
            per_fold.append(score(test, model.predict_proba(test)))
        results[model.name] = {
            k: {"mean": float(np.mean([f[k] for f in per_fold])),
                "std": float(np.std([f[k] for f in per_fold]))}
            for k in per_fold[0]
        }
        print(f"  done: {model.name}")
    return results


def print_table(results):
    cols = ["accuracy", "balanced_accuracy", "log_loss", "brier",
            "change_auc", "mci_to_ad_auc", "cn_to_impaired_auc"]
    short = ["acc", "bal_acc", "logloss", "brier", "chg_auc", "MCI>AD", "CN>imp"]
    width = max(len(n) for n in results) + 2
    print("".ljust(width) + "".join(s.rjust(10) for s in short))
    for name, r in results.items():
        print(name.ljust(width) + "".join(f"{r[c]['mean']:10.4f}" for c in cols))


def main():
    visits = load_visits()
    pairs = build_pairs(visits)
    print(f"{len(pairs)} transition pairs from {pairs['RID'].nunique()} patients")
    print(f"pairs that keep their state: {(pairs['FROM'] == pairs['TO']).mean():.4f}")
    print("missing after carry-forward:",
          {c: round(float(pairs[c].isna().mean()), 3) for c in CLINICAL})
    results = cross_validate(pairs)
    print()
    print_table(results)
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    EVALUATION_PATH.write_text(json.dumps({
        "n_pairs": len(pairs),
        "n_patients": int(pairs["RID"].nunique()),
        "cv": "5-fold GroupKFold by patient",
        "results": results,
    }, indent=2))
    print(f"\nwritten: {EVALUATION_PATH}")


if __name__ == "__main__":
    main()
