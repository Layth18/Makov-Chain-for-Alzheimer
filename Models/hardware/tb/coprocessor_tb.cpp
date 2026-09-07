#include <stdio.h>
#include <stdint.h>
#include <math.h>
#include "coprocessor.h" // Include header, NOT coprocessor_hls.cpp

int main() {
    // -------------------------------------------------------------
    // 1. Prepare the Test Data (MCI patient, 60 months)
    // -------------------------------------------------------------
    int32_t start_cn     = 0;                 // 0.0 * 65536
    int32_t start_mci    = 65536;             // 1.0 * 65536
    int32_t start_ad     = 0;                 // 0.0 * 65536
    int32_t delta_months = 60 * 65536;        // 60.0 * 65536
    int32_t hippo_z      = -1.5 * 65536;      // -1.5 * 65536
    int32_t mmse_z       = -0.068239 * 65536; // -0.0682 * 65536

    int32_t test_input[6] = {start_cn, start_mci, start_ad, delta_months, hippo_z, mmse_z};
    int32_t test_output[3] = {0, 0, 0};

    // -------------------------------------------------------------
    // 2. Run the Hardware Simulation
    // -------------------------------------------------------------
    printf("Starting HLS Hardware Simulation...\n");
    
    // Call the top-level HLS function
    alzheimers_coprocessor(test_input, test_output);

    // -------------------------------------------------------------
    // 3. Verify the Results
    // -------------------------------------------------------------
    double ad_prob  = (double)test_output[0] / 65536.0;
    double cn_prob  = (double)test_output[1] / 65536.0;
    double mci_prob = (double)test_output[2] / 65536.0;

    printf("---------------------------------------------------\n");
    printf("Hardware-Synthesized Forecast Results:\n");
    printf("AD:  %.2f%%\n", ad_prob);
    printf("CN:  %.2f%%\n", cn_prob);
    printf("MCI: %.2f%%\n", mci_prob);
    printf("---------------------------------------------------\n");

    return 0;
}