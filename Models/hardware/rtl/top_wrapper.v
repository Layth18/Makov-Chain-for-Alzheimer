module top_wrapper (
    input wire clk,
    input wire rst,
    output reg done_bit
);

    // Internal registers feeding input data (Q16.16 fixed-point)
    reg signed [31:0] start_cn     = 32'sh00000000;
    reg signed [31:0] start_mci    = 32'sh00010000; // 1.0
    reg signed [31:0] start_ad     = 32'sh00000000;
    reg signed [31:0] delta_months = 32'sh003C0000; // 60.0
    reg signed [31:0] hippo_z      = 32'shFFFE8000; // -1.5
    reg signed [31:0] mmse_z       = 32'shFFFFEE87; // -0.068239

    // Internal output wires
    wire signed [31:0] z_ad, z_cn, z_mci;
    wire signed [31:0] exp_ad, exp_cn, exp_mci;

    // Instantiate your coprocessor hardware core
    coprocessor my_core (
        .clk(clk),
        .rst(rst),
        .start_cn(start_cn),
        .start_mci(start_mci),
        .start_ad(start_ad),
        .delta_months(delta_months),
        .hippo_z(hippo_z),
        .mmse_z(mmse_z),
        .z_ad(z_ad),
        .z_cn(z_cn),
        .z_mci(z_mci),
        .exp_ad(exp_ad),
        .exp_cn(exp_cn),
        .exp_mci(exp_mci)
    );

    // XOR reduction keeps Vivado from optimizing away the math core
    always @(posedge clk) begin
        done_bit <= ^(exp_ad ^ exp_cn ^ exp_mci);
    end

endmodule