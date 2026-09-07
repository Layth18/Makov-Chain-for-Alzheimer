from flask import Flask, jsonify, render_template, request

from ml.predictive_model import STATES, CovariateMarkovModel

app = Flask(__name__)

FILE_MATRIX = "output/markov_transition_matrix.csv"
FILE_PAIRS = "output/patient_transitions_pairs.csv"

# Initialize Model
model = CovariateMarkovModel(FILE_MATRIX, FILE_PAIRS)


@app.route("/")
def index():
    return render_template("index.html", states=STATES)


@app.route("/api/baseline-matrix", methods=["GET"])
def api_baseline_matrix():
    return jsonify(model.baseline_as_dict())


@app.route("/api/forecast", methods=["POST"])
def api_forecast():
    data = request.get_json(force=True)

    try:
        delta_months = float(data.get("delta_months"))
        hippocampus_z = float(data.get("hippocampus_z"))
        mmse_raw = float(data.get("mmse"))
        current_state = str(data.get("current_state", "ALL")).upper()
    except (TypeError, ValueError):
        return jsonify(
            {
                "error": "Months, hippocampus z-score, and MMSE score must all be valid numbers."
            }
        ), 400

    result = model.forecast(delta_months, hippocampus_z, mmse_raw)
    result["selected_state"] = (
        current_state if current_state in STATES else "ALL"
    )

    return jsonify(result)


if __name__ == "__main__":
    app.run(debug=True, port=5000)