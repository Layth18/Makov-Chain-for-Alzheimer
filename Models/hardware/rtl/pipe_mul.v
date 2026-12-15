// Pipelined signed multiplier: p = a * b, valid MUL_LAT cycles after the inputs.
//
// Operands are registered, then the product passes through MUL_LAT - 1 registers.
// Written after the multiplier-with-pipeline template of the Vivado synthesis
// guide (UG901), so the registers are absorbed into the DSP48E1 cascade
// (AREG/BREG, MREG, PREG) that a 32x32 product needs: this is what lets a full
// 32x32 multiply meet 100 MHz on a -1 speed grade 7-series part.
`timescale 1ns / 1ps

module pipe_mul #(
    parameter WA = 32,
    parameter WB = 32,
    parameter MUL_LAT = 5          // >= 2
) (
    input  wire                     clk,
    input  wire signed [WA-1:0]     a,
    input  wire signed [WB-1:0]     b,
    output wire signed [WA+WB-1:0]  p
);
    reg signed [WA-1:0]    a_r;
    reg signed [WB-1:0]    b_r;
    reg signed [WA+WB-1:0] stage [0:MUL_LAT-2];

    integer i;
    always @(posedge clk) begin
        a_r <= a;
        b_r <= b;
        stage[0] <= a_r * b_r;
        for (i = 1; i < MUL_LAT - 1; i = i + 1)
            stage[i] <= stage[i - 1];
    end

    assign p = stage[MUL_LAT - 2];
endmodule
