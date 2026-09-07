import os
import sys
import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    roc_auc_score,
)

# Resolve project root directory
ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from ml.predictive_model import STATES, CovariateMarkovModel


def main():
    matrix_path = os.path.join(ROOT_DIR, "ml", "output", "markov_transition_matrix.csv")
    pairs_path = os.path.join(ROOT_DIR, "ml", "output", "patient_transitions_pairs.csv")

    if not os.path.exists(pairs_path):
        print(f"[ERROR] Real transition pairs file not found at: {pairs_path}")
        return

    print(f"Loading model and ADNI transition data from: {pairs_path}")
    model_wrapper = CovariateMarkovModel(matrix_path, pairs_path)

    # 1. Load data and filter complete records
    df = pd.read_csv(pairs_path).dropna(
        subset=["DX", "next_DX", "DELTA_MONTHS", "Hippocampus", "MMSE"]
    )

    # 2. Recreate categorical dummy columns and feature scaling
    state_dummies = pd.get_dummies(df["DX"], prefix="State")
    df = pd.concat([df, state_dummies], axis=1)
    for state in ["State_CN", "State_MCI", "State_AD"]:
        if state not in df.columns:
            df[state] = 0

    df[["Hippocampus_scaled", "MMSE_scaled"]] = model_wrapper.scaler.transform(
        df[["Hippocampus", "MMSE"]]
    )

    X = df[model_wrapper.x_cols]
    y_true = df["next_DX"]

    # 3. Model inference
    y_pred = model_wrapper.model.predict(X)
    y_proba = model_wrapper.model.predict_proba(X)
    classes = list(model_wrapper.model.classes_)

    # 4. Compute metrics
    acc = accuracy_score(y_true, y_pred)
    auc_ovr = roc_auc_score(y_true, y_proba, multi_class="ovr", labels=classes)
    cm = confusion_matrix(y_true, y_pred, labels=STATES)

    # 5. Report output
    print("\n" + "=" * 60)
    print(f"     REAL ADNI CLINICAL BENCHMARK (N={len(df)})")
    print("=" * 60)
    print(f"Overall Accuracy : {acc:.4f} ({acc * 100:.2f}%)")
    print(f"ROC-AUC (OvR)    : {auc_ovr:.4f}")

    print("\n--- Confusion Matrix ---")
    cm_df = pd.DataFrame(
        cm,
        index=[f"Actual_{s}" for s in STATES],
        columns=[f"Pred_{s}" for s in STATES],
    )
    print(cm_df)

    print("\n--- Classification Report ---")
    print(
        classification_report(
            y_true, y_pred, labels=STATES, target_names=STATES, zero_division=0
        )
    )
    print("=" * 60)


if __name__ == "__main__":
    main()