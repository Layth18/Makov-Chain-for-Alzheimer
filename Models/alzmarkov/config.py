"""Paths and constants shared by the whole project.

Every path is resolved from this file, so scripts work from any directory.
"""

from pathlib import Path

STATES = ["CN", "MCI", "AD"]

MODELS_DIR = Path(__file__).resolve().parent.parent      # .../Stage/Models
PROJECT_DIR = MODELS_DIR.parent                           # .../Stage

DATA_DIR = PROJECT_DIR / "Dataset" / "output"              # written by run_pipeline.R
VISITS_PATH = DATA_DIR / "adni_visits.csv"

ARTIFACTS_DIR = MODELS_DIR / "artifacts"                   # trained model + reports
MODEL_PATH = ARTIFACTS_DIR / "model.json"
EVALUATION_PATH = ARTIFACTS_DIR / "evaluation.json"

HARDWARE_DIR = MODELS_DIR / "hardware"
