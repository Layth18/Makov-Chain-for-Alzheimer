#include <stdio.h>
#include <math.h>

// 1. Hardcode the exact parameters from your JSON
const double weights[3][6] = {
    {-2.332638, -0.314587,  2.395877,  0.020521, -0.364357, -0.982728}, // AD
    { 2.658604, -1.167361, -1.741468, -0.011481,  0.338482,  0.946477}, // CN
    {-0.325966,  1.481948, -0.654409, -0.009039,  0.025875,  0.036251}  // MCI
};
const double biases[3] = {-0.297859, -0.273974, 0.571833};

// 2. Normalization Parameters
const double mmse_mean = 27.225080;
const double mmse_std = 3.298391;

void generate_forecast(int start_cn, int start_mci, int start_ad, double delta_months, double hippo_z, double mmse_raw) {
    
    // Step A: Normalize MMSE
    double mmse_z = (mmse_raw - mmse_mean) / mmse_std;
    
    // Create the Feature Vector X matching JSON order: [CN, MCI, AD, Months, Hippo, MMSE]
    double X[6] = {(double)start_cn, (double)start_mci, (double)start_ad, delta_months, hippo_z, mmse_z};

    double Z[3];
    double exp_Z[3];
    double sum_exp_Z = 0.0;

    // Step B: Hardware Matrix Multiplication (Z = W * X + b)
    for (int i = 0; i < 3; i++) {
        Z[i] = biases[i]; // Start with the bias
        for (int j = 0; j < 6; j++) {
            Z[i] += weights[i][j] * X[j]; // Multiply and accumulate
        }
        
        // Step C: Softmax Numerator (e^Z)
        exp_Z[i] = exp(Z[i]);
        sum_exp_Z += exp_Z[i];
    }

    // Step D: Softmax Denominator (Normalize probabilities)
    printf("Hardware-ready Forecast (Start State: CN=%d, MCI=%d, AD=%d)\n", start_cn, start_mci, start_ad);
    printf("---------------------------------------------------\n");
    printf("AD:  %.2f%%\n", (exp_Z[0] / sum_exp_Z) * 100);
    printf("CN:  %.2f%%\n", (exp_Z[1] / sum_exp_Z) * 100);
    printf("MCI: %.2f%%\n\n", (exp_Z[2] / sum_exp_Z) * 100);
}

int main() {
    // Let's test the patient profile from your web console:
    // Starting state = MCI (0, 1, 0)
    // 60 months, -1.5 Hippocampus Z-score, 27 raw MMSE
    generate_forecast(0, 1, 0, 60.0, -1.5, 27.0);
    
    return 0;
}