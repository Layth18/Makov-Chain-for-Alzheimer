// =============================================================================
// ctmc_core: covariate-adjusted CTMC forecast  P = exp(Q(x) * dt)
// =============================================================================
// Bit-exact implementation of alzmarkov.hardware.ctmc_fixed (the Python
// reference is the specification; see that module for the algorithm).
//
//   inputs : x_flat  NCOV covariates, Q16.16 (missing values already imputed)
//            dt      horizon in years, Q16.16
//   outputs: p_flat  3x3 transition matrix, Q2.30, row-major
//                    p[r*3+c] = P(state c at t+dt | state r at t), states CN, MCI, AD
//
// Handshake: pulse `start` for one cycle while idle; inputs are latched then.
// `busy` stays high during the computation; `done` rises when p_flat is valid
// and stays high until the next start.
//
// Datapath: one scalar multiplier (standardisation, log-intensities, exp,
// scaling) and nine parallel multipliers forming a 3x3 matrix-multiply unit
// (Taylor series of exp(B) in Horner form, then repeated squaring).
// Every product is registered before it is used.
// =============================================================================
`timescale 1ns / 1ps

module ctmc_core (
    input  wire                 clk,
    input  wire                 rst,
    input  wire                 start,
    input  wire [8*32-1:0]      x_flat,
    input  wire signed [31:0]   dt,
    output reg                  busy,
    output reg                  done,
    output wire [9*32-1:0]      p_flat,
    output reg  [4:0]           scaling_s     // scaling exponent used (diagnostics)
);

    `include "ctmc_params.vh"

    localparam signed [31:0] ONE_P  = 32'sd1073741824;      // 1.0 in Q2.30
    localparam signed [63:0] Z_MAX  = 64'sd327680;          // 5.0 in Q16.16
    localparam signed [63:0] ETA_LO = -64'sd655360;         // -10.0
    localparam signed [63:0] ETA_HI = 64'sd262144;          //  4.0

    localparam [4:0]
        S_IDLE  = 5'd0,  S_STD0  = 5'd1,  S_STD1  = 5'd2,
        S_ETAI  = 5'd3,  S_ETA0  = 5'd4,  S_ETA1  = 5'd5,
        S_EXP0  = 5'd6,  S_EXP1  = 5'd7,  S_EXP2  = 5'd8,  S_EXP3  = 5'd9,
        S_NORM0 = 5'd10, S_NORM1 = 5'd11,
        S_BLD0  = 5'd12, S_BLD1  = 5'd13, S_BLD2  = 5'd14,
        S_MM0   = 5'd15, S_MM1   = 5'd16, S_MM2   = 5'd17, S_MM3 = 5'd18,
        S_MM4   = 5'd19, S_MM5   = 5'd20, S_DONE  = 5'd21;

    reg [4:0] state;

    // ---- registers ------------------------------------------------------------
    reg signed [31:0] x  [0:NCOV-1];
    reg signed [31:0] z  [0:NCOV-1];
    reg signed [31:0] q  [0:NTRANS-1];      // intensities, Q8.24
    reg signed [31:0] bq [0:NTRANS-1];      // scaled off-diagonal entries of B, Q2.30
    reg signed [31:0] B  [0:8];
    reg signed [31:0] T  [0:8];
    reg signed [31:0] dt_r;

    reg signed [63:0] sprod;                // scalar product register
    reg signed [63:0] acc;                  // log-intensity accumulator
    reg signed [31:0] eta;
    reg signed [31:0] kexp;                 // integer part of eta*log2(e)
    reg        [5:0]  lut_idx;
    reg        [9:0]  lut_frac;

    reg [3:0] j;                            // covariate index
    reg [2:0] t;                            // transition index
    reg [3:0] k;                            // Taylor term
    reg [4:0] sq;                           // squarings done
    reg [1:0] mi;                           // inner index of the matrix product
    reg       squaring;                     // 0: Taylor (X = B), 1: squaring (X = T)

    genvar gi;
    generate
        for (gi = 0; gi < 9; gi = gi + 1) begin : g_out
            assign p_flat[gi*32 +: 32] = T[gi];
        end
    endgenerate

    // ---- scalar combinational helpers ------------------------------------------
    wire signed [31:0] x_in [0:NCOV-1];
    generate
        for (gi = 0; gi < NCOV; gi = gi + 1) begin : g_xin
            assign x_in[gi] = x_flat[gi*32 +: 32];
        end
    endgenerate

    wire signed [31:0] mean_j   = p_mean(j);
    wire signed [31:0] alpha_t  = p_alpha(t);
    wire signed [32:0] std_diff = x[j] - mean_j;               // 33 bits: cannot overflow
    wire signed [63:0] std_val  = sprod >>> 16;
    wire signed [63:0] acc_sum  = acc + sprod;
    wire signed [63:0] eta_full = acc_sum >>> 16;
    wire signed [31:0] exp_y    = sprod >>> 16;                 // eta*log2(e), Q16.16
    wire signed [31:0] pow2_lo  = p_pow2({1'b0, lut_idx});
    wire signed [31:0] pow2_hi  = p_pow2({1'b0, lut_idx} + 7'd1);
    wire signed [31:0] pow2_val = pow2_lo + (sprod >>> 10);     // Q3.29
    wire        [4:0]  exp_shift = 5'd5 - kexp[4:0];            // 5 - k, in 0..20

    wire signed [31:0] exit_cn  = q[0] + q[4];
    wire signed [31:0] exit_mci = q[1] + q[2];
    wire signed [31:0] exit_ad  = q[3];
    wire signed [31:0] exit_max = (exit_cn >= exit_mci)
                                  ? ((exit_cn  >= exit_ad) ? exit_cn  : exit_ad)
                                  : ((exit_mci >= exit_ad) ? exit_mci : exit_ad);

    // scaling exponent: smallest s >= 0 with n_raw <= 2^(s+14)
    wire signed [63:0] n_raw = sprod >>> 24;
    wire        [63:0] n_m1  = n_raw - 64'd1;
    reg         [6:0]  n_bitlen;
    integer bi;
    always @* begin
        n_bitlen = 7'd0;
        for (bi = 0; bi < 64; bi = bi + 1)
            if (n_m1[bi]) n_bitlen = bi + 1;
    end
    wire [4:0] s_next = (n_raw <= 0 || n_bitlen <= 7'd14) ? 5'd0 : (n_bitlen - 7'd14);

    // ---- 3x3 matrix-multiply unit ------------------------------------------------
    reg  signed [63:0] mprod [0:8];
    reg  signed [63:0] macc  [0:8];
    wire signed [31:0] m_scaled [0:8];     // (B T) entry, Q2.30
    wire signed [31:0] inv_k = p_inv(k);

    generate
        for (gi = 0; gi < 9; gi = gi + 1) begin : g_mm
            localparam integer R = gi / 3;
            localparam integer C = gi % 3;
            wire signed [31:0] lhs = squaring ? T[R*3 + mi] : B[R*3 + mi];
            wire signed [31:0] rhs = T[mi*3 + C];
            assign m_scaled[gi] = macc[gi] >>> 30;

            always @(posedge clk) begin
                case (state)
                    S_MM0, S_MM1, S_MM2: mprod[gi] <= lhs * rhs;
                    S_MM4:               mprod[gi] <= m_scaled[gi] * inv_k;
                    default: ;
                endcase
                case (state)
                    S_MM1: macc[gi] <= mprod[gi];
                    S_MM2, S_MM3: macc[gi] <= macc[gi] + mprod[gi];
                    default: ;
                endcase
            end
        end
    endgenerate

    // ---- control + scalar datapath -------------------------------------------------
    integer ii;
    always @(posedge clk) begin
        if (rst) begin
            state <= S_IDLE;
            busy <= 1'b0;
            done <= 1'b0;
            scaling_s <= 5'd0;
        end else begin
            case (state)
            S_IDLE: if (start) begin
                for (ii = 0; ii < NCOV; ii = ii + 1) x[ii] <= x_in[ii];
                dt_r <= dt;
                j <= 4'd0;
                busy <= 1'b1;
                done <= 1'b0;
                state <= S_STD0;
            end

            // z_j = clip((x_j - mean_j) * invstd_j, +-5)
            S_STD0: begin
                sprod <= std_diff * p_invstd(j);
                state <= S_STD1;
            end
            S_STD1: begin
                z[j] <= (std_val > Z_MAX) ? Z_MAX[31:0] : (std_val < -Z_MAX) ? -Z_MAX[31:0] : std_val[31:0];
                if (j == NCOV - 1) begin
                    t <= 3'd0;
                    state <= S_ETAI;
                end else begin
                    j <= j + 4'd1;
                    state <= S_STD0;
                end
            end

            // eta_t = clamp(alpha_t + sum_j beta_tj z_j, -10, 4)
            S_ETAI: begin
                acc <= alpha_t <<< 16;          // sign-extended to 64 bits, then shifted
                j <= 4'd0;
                state <= S_ETA0;
            end
            S_ETA0: begin
                sprod <= p_beta(t * NCOV + j) * z[j];
                state <= S_ETA1;
            end
            S_ETA1: begin
                if (j == NCOV - 1) begin
                    eta <= (eta_full > ETA_HI) ? ETA_HI[31:0] : (eta_full < ETA_LO) ? ETA_LO[31:0] : eta_full[31:0];
                    state <= S_EXP0;
                end else begin
                    acc <= acc_sum;
                    j <= j + 4'd1;
                    state <= S_ETA0;
                end
            end

            // q_t = 2^(eta log2 e): table + linear interpolation, then shift
            S_EXP0: begin
                sprod <= eta * LOG2E;
                state <= S_EXP1;
            end
            S_EXP1: begin
                kexp     <= exp_y >>> 16;
                lut_idx  <= exp_y[15:10];
                lut_frac <= exp_y[9:0];
                state <= S_EXP2;
            end
            S_EXP2: begin
                sprod <= (pow2_hi - pow2_lo) * $signed({1'b0, lut_frac});
                state <= S_EXP3;
            end
            S_EXP3: begin
                q[t] <= pow2_val >>> exp_shift;
                if (t == NTRANS - 1) begin
                    state <= S_NORM0;
                end else begin
                    t <= t + 3'd1;
                    state <= S_ETAI;
                end
            end

            // scaling: s such that ||Q dt|| / 2^s <= 0.5
            S_NORM0: begin
                sprod <= exit_max * dt_r;
                state <= S_NORM1;
            end
            S_NORM1: begin
                scaling_s <= s_next;
                t <= 3'd0;
                state <= S_BLD0;
            end

            // off-diagonal entries of B = Q dt / 2^s, Q2.30
            S_BLD0: begin
                sprod <= q[t] * dt_r;
                state <= S_BLD1;
            end
            S_BLD1: begin
                bq[t] <= sprod >>> (6'd10 + scaling_s);
                if (t == NTRANS - 1) state <= S_BLD2;
                else begin
                    t <= t + 3'd1;
                    state <= S_BLD0;
                end
            end
            S_BLD2: begin
                // transitions: 0 CN->MCI, 1 MCI->CN, 2 MCI->AD, 3 AD->MCI, 4 CN->AD
                B[0] <= -(bq[0] + bq[4]); B[1] <= bq[0];           B[2] <= bq[4];
                B[3] <= bq[1];            B[4] <= -(bq[1] + bq[2]); B[5] <= bq[2];
                B[6] <= 32'sd0;           B[7] <= bq[3];           B[8] <= -bq[3];
                for (ii = 0; ii < 9; ii = ii + 1)
                    T[ii] <= (ii % 4 == 0) ? ONE_P : 32'sd0;
                k <= TAYLOR_DEGREE[3:0];
                squaring <= 1'b0;
                sq <= 5'd0;
                mi <= 2'd0;
                state <= S_MM0;
            end

            // matrix product X T over three cycles (products registered first)
            S_MM0: begin mi <= 2'd1; state <= S_MM1; end
            S_MM1: begin mi <= 2'd2; state <= S_MM2; end
            S_MM2: begin mi <= 2'd0; state <= S_MM3; end
            S_MM3: state <= S_MM4;            // last accumulation; result valid in S_MM4
            S_MM4: begin
                if (squaring) begin
                    for (ii = 0; ii < 9; ii = ii + 1) T[ii] <= m_scaled[ii];
                    if (sq + 5'd1 == scaling_s) state <= S_DONE;
                    else begin
                        sq <= sq + 5'd1;
                        state <= S_MM0;
                    end
                end else begin
                    state <= S_MM5;
                end
            end
            S_MM5: begin
                // T = I + (B T) / k
                for (ii = 0; ii < 9; ii = ii + 1)
                    T[ii] <= ((ii % 4 == 0) ? ONE_P : 32'sd0) + (mprod[ii] >>> 30);
                if (k == 4'd1) begin
                    if (scaling_s == 5'd0) state <= S_DONE;
                    else begin
                        squaring <= 1'b1;
                        state <= S_MM0;
                    end
                end else begin
                    k <= k - 4'd1;
                    state <= S_MM0;
                end
            end

            S_DONE: begin
                busy <= 1'b0;
                done <= 1'b1;
                state <= S_IDLE;
            end

            default: state <= S_IDLE;
            endcase
        end
    end

endmodule
