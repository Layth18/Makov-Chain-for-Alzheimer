`timescale 1ns/1ps

module coprocessor_tb;

    reg clk;
    reg rst;
    reg signed [31:0] start_cn;
    reg signed [31:0] start_mci;
    reg signed [31:0] start_ad;
    reg signed [31:0] delta_months;
    reg signed [31:0] hippo_z;
    reg signed [31:0] mmse_z;

    // Wires for the new outputs
    wire signed [31:0] z_ad, z_cn, z_mci;
    wire signed [31:0] exp_ad, exp_cn, exp_mci;

    // Instantiate the Device Under Test (DUT)
    coprocessor dut (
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

    // Generate 100MHz clock (10ns period)
    always #5 clk = ~clk;

    initial begin
        // Output file configuration for GTKWave / TerosHDL
        $dumpfile("coprocessor.vcd");
        $dumpvars(0, coprocessor_tb);

        // Initialize signals
        clk = 0;
        rst = 1;

        // Load exact test input values scaled by 65536 (2^16)
        start_cn     = 32'sd0;           // 0.0 * 65536
        start_mci    = 32'sd65536;       // 1.0 * 65536
        start_ad     = 32'sd0;           // 0.0 * 65536
        delta_months = 32'sd3932160;     // 60.0 * 65536
        hippo_z      = -32'sd98304;      // -1.5 * 65536
        mmse_z       = -32'sd4472;       // -0.0682 * 65536

        #20;
        rst = 0; // Release Reset

        #20;
        // Print raw fixed-point integer values and converted decimals
        $display("----------------------------------------");
        $display("Raw Fixed-Point Outputs (Z Logits):");
        $display("z_ad  = %d (%f)", z_ad,  $itor(z_ad) / 65536.0);
        $display("z_cn  = %d (%f)", z_cn,  $itor(z_cn) / 65536.0);
        $display("z_mci = %d (%f)", z_mci, $itor(z_mci) / 65536.0);
        $display("----------------------------------------");
        $display("Converted Exponential LUT Outputs (e^Z):");
        $display("exp_ad  = %f", $itor(exp_ad) / 65536.0);
        $display("exp_cn  = %f", $itor(exp_cn) / 65536.0);
        $display("exp_mci = %f", $itor(exp_mci) / 65536.0);
        $display("----------------------------------------");

        $finish;
    end

endmodule