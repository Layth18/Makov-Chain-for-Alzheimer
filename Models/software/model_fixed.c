#include <stdio.h>
#include <stdint.h>

// 1. Define Fixed-Point Macros (Q16.16)
#define SHIFT 16
#define SCALE (1 << SHIFT) // 65536

// Convert float to fixed-point integer
#define FLOAT_TO_FIXED(x) ((int32_t)((x) * SCALE))
// Convert fixed-point integer back to float (for printing/debugging)
#define FIXED_TO_FLOAT(x) (((double)(x)) / SCALE)
// Multiply two fixed-point numbers and shift back
#define FIXED_MUL(a, b)   (int32_t)(((int64_t)(a) * (b)) >> SHIFT)

// 2. Hardcode parameters as 32-bit INTEGERS, not floats
const int32_t weights_fixed[3][6] = {
    {FLOAT_TO_FIXED(-2.332638), FLOAT_TO_FIXED(-0.314587), FLOAT_TO_FIXED(2.395877), FLOAT_TO_FIXED(0.020521), FLOAT_TO_FIXED(-0.364357), FLOAT_TO_FIXED(-0.982728)},
    {FLOAT_TO_FIXED(2.658604), FLOAT_TO_FIXED(-1.167361), FLOAT_TO_FIXED(-1.741468), FLOAT_TO_FIXED(-0.011481), FLOAT_TO_FIXED(0.338482), FLOAT_TO_FIXED(0.946477)},
    {FLOAT_TO_FIXED(-0.325966), FLOAT_TO_FIXED(1.481948), FLOAT_TO_FIXED(-0.654409), FLOAT_TO_FIXED(-0.009039), FLOAT_TO_FIXED(0.025875), FLOAT_TO_FIXED(0.036251)}
};

const int32_t biases_fixed[3] = {
    FLOAT_TO_FIXED(-0.297859), 
    FLOAT_TO_FIXED(-0.273974), 
    FLOAT_TO_FIXED(0.571833)
};

void generate_forecast_fixed(int32_t start_cn, int32_t start_mci, int32_t start_ad, int32_t delta_months, int32_t hippo_z, int32_t mmse_z) {
    
    // Feature vector is now entirely fixed-point integers
    int32_t X_fixed[6] = {start_cn, start_mci, start_ad, delta_months, hippo_z, mmse_z};
    int32_t Z_fixed[3];

    // Hardware-ready Matrix Multiplication (using ONLY integers)
    for (int i = 0; i < 3; i++) {
        Z_fixed[i] = biases_fixed[i]; 
        for (int j = 0; j < 6; j++) {
            // FIXED_MUL translates directly to a hardware DSP multiplier
            Z_fixed[i] += FIXED_MUL(weights_fixed[i][j], X_fixed[j]);
        }
    }

    // Print the raw integer output and the floating-point equivalent for debugging
    printf("Fixed-point Z[0] (AD) : %d (Float: %f)\n", Z_fixed[0], FIXED_TO_FLOAT(Z_fixed[0]));
    printf("Fixed-point Z[1] (CN) : %d (Float: %f)\n", Z_fixed[1], FIXED_TO_FLOAT(Z_fixed[1]));
    printf("Fixed-point Z[2] (MCI): %d (Float: %f)\n", Z_fixed[2], FIXED_TO_FLOAT(Z_fixed[2]));
}

int main() {
    // We are testing the same patient: MCI (0, 1, 0), 60 months, -1.5 Hippo Z-score.
    // (For MMSE = 27.0, the Z-score is roughly -0.068239 based on the mean/std)
    
    // Convert our test inputs to Q16.16 Fixed-Point integers before sending them to hardware
    int32_t start_cn     = FLOAT_TO_FIXED(0.0);
    int32_t start_mci    = FLOAT_TO_FIXED(1.0);
    int32_t start_ad     = FLOAT_TO_FIXED(0.0);
    int32_t delta_months = FLOAT_TO_FIXED(60.0);
    int32_t hippo_z      = FLOAT_TO_FIXED(-1.5);
    int32_t mmse_z       = FLOAT_TO_FIXED(-0.068239);

    printf("Simulating Hardware Coprocessor (Fixed-Point Q16.16)\n");
    printf("---------------------------------------------------\n");
    
    generate_forecast_fixed(start_cn, start_mci, start_ad, delta_months, hippo_z, mmse_z);
    
    return 0;
}