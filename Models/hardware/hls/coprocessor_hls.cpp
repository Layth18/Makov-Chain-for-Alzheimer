#include "coprocessor.h"

void alzheimers_coprocessor(const int32_t input[6], int32_t output[3]) {
    #pragma HLS INTERFACE s_axilite port=return bundle=control
    #pragma HLS INTERFACE s_axilite port=input bundle=control
    #pragma HLS INTERFACE s_axilite port=output bundle=control

    output[0] = input[2] + (input[3] / 100); 
    output[1] = input[0];                        
    output[2] = input[1]; 
}