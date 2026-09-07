module coprocessor (
    input  wire clk,
    input  wire rst,
    
    // Feature Vector (X) - Q16.16 Fixed-Point
    input  wire signed [31:0] start_cn,
    input  wire signed [31:0] start_mci,
    input  wire signed [31:0] start_ad,
    input  wire signed [31:0] delta_months,
    input  wire signed [31:0] hippo_z,
    input  wire signed [31:0] mmse_z,
    
    // Logit Outputs (Z) - Q16.16 Fixed-Point
    output reg  signed [31:0] z_ad,
    output reg  signed [31:0] z_cn,
    output reg  signed [31:0] z_mci,

    // Exponentiated Outputs (e^Z) - Q16.16 Fixed-Point
    output wire signed [31:0] exp_ad,
    output wire signed [31:0] exp_cn,
    output wire signed [31:0] exp_mci
);

    // ---------------------------------------------------------
    // 1. Exponential Look-Up Table (Block ROM)
    // ---------------------------------------------------------
    reg signed [31:0] exp_lut [0:511];

    initial begin
        // Load the generated hexadecimal memory file into the ROM
        $readmemh("exp_lut.mem", exp_lut);
    end

    // ---------------------------------------------------------
    // 2. Hardware Fixed-Point Multiplier Function
    // ---------------------------------------------------------
    function signed [31:0] fixed_mul;
        input signed [31:0] a;
        input signed [31:0] b;
        reg signed [63:0] temp;
        begin
            temp = a * b;
            fixed_mul = temp >>> 16;
        end
    endfunction

    // ---------------------------------------------------------
    // 3. Hardcoded Weights and Biases (Pre-scaled by 65536)
    // ---------------------------------------------------------
    localparam signed [31:0] W_AD_0 = -32'sd152871; // -2.332638
    localparam signed [31:0] W_AD_1 = -32'sd20616;  // -0.314587
    localparam signed [31:0] W_AD_2 =  32'sd157015; //  2.395877
    localparam signed [31:0] W_AD_3 =  32'sd1344;   //  0.020521
    localparam signed [31:0] W_AD_4 = -32'sd23878;  // -0.364357
    localparam signed [31:0] W_AD_5 = -32'sd64404;  // -0.982728
    localparam signed [31:0] B_AD   = -32'sd19520;  // -0.297859

    localparam signed [31:0] W_CN_0 =  32'sd174235; //  2.658604
    localparam signed [31:0] W_CN_1 = -32'sd76504;  // -1.167361
    localparam signed [31:0] W_CN_2 = -32'sd114126; // -1.741468
    localparam signed [31:0] W_CN_3 = -32'sd752;    // -0.011481
    localparam signed [31:0] W_CN_4 =  32'sd22182;  //  0.338482
    localparam signed [31:0] W_CN_5 =  32'sd62028;  //  0.946477
    localparam signed [31:0] B_CN   = -32'sd17955;  // -0.273974

    localparam signed [31:0] W_MCI_0 = -32'sd21362;  // -0.325966
    localparam signed [31:0] W_MCI_1 =  32'sd97120;  //  1.481948
    localparam signed [31:0] W_MCI_2 = -32'sd42887;  // -0.654409
    localparam signed [31:0] W_MCI_3 = -32'sd592;    // -0.009039
    localparam signed [31:0] W_MCI_4 =  32'sd1695;   //  0.025875
    localparam signed [31:0] W_MCI_5 =  32'sd2375;   //  0.036251
    localparam signed [31:0] B_MCI   =  32'sd37475;  //  0.571833

    // ---------------------------------------------------------
    // 4. Matrix Multiplication Logic (Registers)
    // ---------------------------------------------------------
    always @(posedge clk or posedge rst) begin
        if (rst) begin
            z_ad  <= 32'sd0;
            z_cn  <= 32'sd0;
            z_mci <= 32'sd0;
        end else begin
            z_ad  <= B_AD  + fixed_mul(W_AD_0, start_cn)  + fixed_mul(W_AD_1, start_mci) + fixed_mul(W_AD_2, start_ad) + fixed_mul(W_AD_3, delta_months) + fixed_mul(W_AD_4, hippo_z) + fixed_mul(W_AD_5, mmse_z);
            z_cn  <= B_CN  + fixed_mul(W_CN_0, start_cn)  + fixed_mul(W_CN_1, start_mci) + fixed_mul(W_CN_2, start_ad) + fixed_mul(W_CN_3, delta_months) + fixed_mul(W_CN_4, hippo_z) + fixed_mul(W_CN_5, mmse_z);
            z_mci <= B_MCI + fixed_mul(W_MCI_0, start_cn) + fixed_mul(W_MCI_1, start_mci) + fixed_mul(W_MCI_2, start_ad) + fixed_mul(W_MCI_3, delta_months) + fixed_mul(W_MCI_4, hippo_z) + fixed_mul(W_MCI_5, mmse_z);
        end
    end

    // ---------------------------------------------------------
    // 5. LUT Indexing and Output Routing
    // ---------------------------------------------------------
    // Calculate raw indices: (Z >> 11) + 256
    wire signed [31:0] raw_idx_ad  = (z_ad  >>> 11) + 256;
    wire signed [31:0] raw_idx_cn  = (z_cn  >>> 11) + 256;
    wire signed [31:0] raw_idx_mci = (z_mci >>> 11) + 256;

    // Clamp indices between 0 and 511 to prevent memory bounds violations
    wire [8:0] safe_idx_ad  = (raw_idx_ad  < 0) ? 9'd0 : (raw_idx_ad  > 511) ? 9'd511 : raw_idx_ad[8:0];
    wire [8:0] safe_idx_cn  = (raw_idx_cn  < 0) ? 9'd0 : (raw_idx_cn  > 511) ? 9'd511 : raw_idx_cn[8:0];
    wire [8:0] safe_idx_mci = (raw_idx_mci < 0) ? 9'd0 : (raw_idx_mci > 511) ? 9'd511 : raw_idx_mci[8:0];

    // Assign final Exponentiated outputs using the Look-Up Table
    assign exp_ad  = exp_lut[safe_idx_ad];
    assign exp_cn  = exp_lut[safe_idx_cn];
    assign exp_mci = exp_lut[safe_idx_mci];

endmodule