import json
from predictive_model import CovariateMarkovModel

def export_hardware_parameters():
    print("Loading model and training data...")
    # Instantiate your model to train it and generate the parameters
    model_instance = CovariateMarkovModel(
        matrix_path="output/markov_transition_matrix.csv", 
        pairs_path="output/patient_transitions_pairs.csv"
    )
    
    # Extract Logistic Regression parameters
    # coef_ shape will be (3 classes, 6 features)
    weights = model_instance.model.coef_.tolist() 
    # intercept_ shape will be (3 classes,)
    biases = model_instance.model.intercept_.tolist()
    classes = list(model_instance.model.classes_)
    features = model_instance.x_cols

    # Extract Standard Scaler parameters for MMSE and Hippocampus
    hippo_mean = float(model_instance.hippocampus_mean)
    hippo_std = float(model_instance.hippocampus_std)
    mmse_mean = float(model_instance.mmse_mean)
    mmse_std = float(model_instance.mmse_std)

    # Package everything into a dictionary
    hardware_data = {
        "metadata": {
            "description": "Raw weights and biases for hardware coprocessor",
            "classes": classes,
            "features": features
        },
        "scaler": {
            "hippocampus": {"mean": hippo_mean, "std": hippo_std},
            "mmse": {"mean": mmse_mean, "std": mmse_std}
        },
        "model": {
            "weights": weights,
            "biases": biases
        }
    }

    # Export to JSON
    output_filename = "hardware_parameters.json"
    with open(output_filename, "w") as f:
        json.dump(hardware_data, f, indent=4)
        
    print(f"\n[SUCCESS] Extracted raw math parameters to {output_filename}")
    print(f"Weights Matrix Shape: {len(weights)} x {len(weights[0])}")
    print(f"Biases Vector Shape: {len(biases)}")

if __name__ == '__main__':
    export_hardware_parameters()