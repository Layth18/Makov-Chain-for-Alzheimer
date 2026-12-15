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
// Datapath
//   * one pipelined scalar multiplier (standardisation, log-intensities, exp,
//     scaling). Operations of a phase are streamed: one is issued per cycle and
//     results are consumed, in order, MUL_LAT cycles later (a valid shift
//     register tracks them), so the pipeline latency is paid once per phase.
//   * nine pipelined multipliers forming a 3x3 matrix-multiply unit (Taylor
//     series of exp(B) in Horner form, then repeated squaring).
//   * every result goes through a register before any further arithmetic, so
//     no path holds more than one multiply or one wide add.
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

    localparam MUL_LAT = 5;
    localparam signed [31:0] ONE_P  = 32'sd1073741824;      // 1.0 in Q2.30
    localparam signed [63:0] Z_MAX  = 64'sd327680;          // 5.0 in Q16.16
    localparam signed [63:0] ETA_LO = -64'sd655360;         // -10.0
    localparam signed [63:0] ETA_HI = 64'sd262144;          //  4.0

    // phases
    localparam [3:0]
        P_IDLE = 4'd0, P_STD = 4'd1, P_ETA = 4'd2, P_EXP1 = 4'd3, P_EXP2 = 4'd4,
        P_NORM = 4'd5, P_BLD = 4'd6, P_ASM = 4'd7, P_MM = 4'd8, P_DONE = 4'd9;
    // matrix-unit sub-steps
    localparam [2:0]
        M_ISSUE = 3'd0, M_WAIT = 3'd1, M_RESULT = 3'd2, M_SCALE = 3'd3, M_SWAIT = 3'd4;

    reg [3:0] phase;
    reg [2:0] mstep;

    // ---- state ----------------------------------------------------------------
    reg signed [31:0] x  [0:NCOV-1];
    reg signed [31:0] z  [0:NCOV-1];
    reg signed [31:0] eta[0:NTRANS-1];
    reg signed [31:0] kexp[0:NTRANS-1];
    reg        [9:0]  frac[0:NTRANS-1];
    reg signed [31:0] lo [0:NTRANS-1];     // 2^(idx/64), Q3.29
    reg signed [31:0] dlo[0:NTRANS-1];     // 2^((idx+1)/64) - 2^(idx/64)
    reg signed [31:0] q  [0:NTRANS-1];     // intensities, Q8.24
    reg signed [31:0] bq [0:NTRANS-1];     // off-diagonal entries of B, Q2.30
    reg signed [31:0] B  [0:8];
    reg signed [31:0] T  [0:8];
    reg signed [31:0] dt_r;

    genvar gi;
    generate
        for (gi = 0; gi < 9; gi = gi + 1) begin : g_out
            assign p_flat[gi*32 +: 32] = T[gi];
        end
    endgenerate

    wire signed [31:0] x_in [0:NCOV-1];
    generate
        for (gi = 0; gi < NCOV; gi = gi + 1) begin : g_xin
            assign x_in[gi] = x_flat[gi*32 +: 32];
        end
    endgenerate

    // ---- streaming control of the scalar multiplier ----------------------------
    reg  [5:0] n_items;           // operations in the current phase
    reg  [5:0] issued, received;
    reg  [2:0] it_t, it_j;        // issue-side (transition, covariate) counters
    reg  [2:0] rc_t, rc_j;        // receive-side counters
    reg  [1:0] drain;             // cycles left for post-processing registers
    reg  [MUL_LAT-1:0] svalid;    // svalid[MUL_LAT-1]: scalar product valid now
    wire issuing = (phase >= P_STD && phase <= P_BLD) && (issued < n_items);
    wire s_out_valid = svalid[MUL_LAT-1];

    // operand selection, registered inside pipe_mul
    reg  signed [32:0] sa;
    reg  signed [31:0] sb;
    wire signed [31:0] exit_cn  = q[0] + q[4];
    wire signed [31:0] exit_mci = q[1] + q[2];
    wire signed [31:0] exit_ad  = q[3];
    wire signed [31:0] exit_max = (exit_cn >= exit_mci)
                                  ? ((exit_cn  >= exit_ad) ? exit_cn  : exit_ad)
                                  : ((exit_mci >= exit_ad) ? exit_mci : exit_ad);
    wire [5:0] issue_idx = issued;                       // item index for 1-D phases
    always @* begin
        sa = 33'sd0;
        sb = 32'sd0;
        case (phase)
            P_STD:  begin sa = x[issue_idx[2:0]] - p_mean(issue_idx[3:0]); sb = p_invstd(issue_idx[3:0]); end
            P_ETA:  begin sa = p_beta(it_t * NCOV + it_j);                 sb = z[it_j];                 end
            P_EXP1: begin sa = eta[issue_idx[2:0]];                        sb = LOG2E;                   end
            P_EXP2: begin sa = dlo[issue_idx[2:0]];                        sb = {22'd0, frac[issue_idx[2:0]]}; end
            P_NORM: begin sa = exit_max;                                   sb = dt_r;                    end
            P_BLD:  begin sa = q[issue_idx[2:0]];                          sb = dt_r;                    end
            default: ;
        endcase
    end

    wire signed [64:0] sprod;
    pipe_mul #(.WA(33), .WB(32), .MUL_LAT(MUL_LAT)) u_smul (.clk(clk), .a(sa), .b(sb), .p(sprod));

    // ---- post-processing registers ----------------------------------------------
    reg  signed [63:0] acc;                         // log-intensity accumulator
    reg  signed [63:0] acc_fin;
    reg                fin;
    reg        [2:0]   fin_t;
    wire signed [63:0] eta_full = acc_fin >>> 16;

    reg  signed [31:0] qpre;
    reg                qpre_v;
    reg        [2:0]   qpre_i;
    wire       [4:0]   exp_shift = 5'd5 - kexp[qpre_i][4:0];   // 5 - k, in 0..20

    reg  signed [63:0] nraw;                        // ||Q dt||_inf, Q16.16
    reg                nraw_v;
    wire        [63:0] n_m1 = nraw - 64'd1;
    reg         [6:0]  n_bitlen;
    integer bi;
    always @* begin
        n_bitlen = 7'd0;
        for (bi = 0; bi < 64; bi = bi + 1)
            if (n_m1[bi]) n_bitlen = bi + 1;
    end
    wire [4:0] s_next = (nraw <= 0 || n_bitlen <= 7'd14) ? 5'd0 : (n_bitlen - 7'd14);

    wire signed [63:0] sp64   = sprod[63:0];
    wire signed [63:0] std_v  = sp64 >>> 16;
    wire signed [31:0] exp_y  = sp64 >>> 16;        // eta*log2(e), Q16.16
    wire signed [31:0] next_alpha = p_alpha(rc_t + 3'd1);
    wire signed [31:0] pw_lo  = p_pow2({1'b0, exp_y[15:10]});
    wire signed [31:0] pw_hi  = p_pow2({1'b0, exp_y[15:10]} + 7'd1);

    // ---- 3x3 matrix-multiply unit ---------------------------------------------------
    reg        [1:0]   mi;                          // inner index being issued
    reg        [1:0]   mrecv;
    reg        [MUL_LAT-1:0] mvalid;
    reg                squaring;
    reg        [3:0]   k;                           // Taylor term
    reg        [4:0]   sq;                          // squarings done
    wire               m_issue = (phase == P_MM) && (mstep == M_ISSUE || mstep == M_SCALE);
    wire               m_out_valid = mvalid[MUL_LAT-1];
    wire signed [31:0] inv_k = p_inv(k);

    reg  signed [63:0] macc [0:8];
    wire signed [63:0] mprod [0:8];
    wire signed [31:0] m_scaled [0:8];

    generate
        for (gi = 0; gi < 9; gi = gi + 1) begin : g_mm
            localparam integer R = gi / 3;
            localparam integer C = gi % 3;
            wire signed [31:0] lhs = squaring ? T[R*3 + mi] : B[R*3 + mi];
            wire signed [31:0] rhs = T[mi*3 + C];
            wire signed [31:0] ma  = (mstep == M_SCALE) ? m_scaled[gi] : lhs;
            wire signed [31:0] mb  = (mstep == M_SCALE) ? inv_k        : rhs;
            assign m_scaled[gi] = macc[gi] >>> 30;

            pipe_mul #(.WA(32), .WB(32), .MUL_LAT(MUL_LAT)) u_mmul (.clk(clk), .a(ma), .b(mb), .p(mprod[gi]));

            always @(posedge clk) begin
                if (phase == P_MM && mstep == M_WAIT && m_out_valid)
                    macc[gi] <= (mrecv == 2'd0) ? mprod[gi] : macc[gi] + mprod[gi];
            end
        end
    endgenerate

    // ---- control -------------------------------------------------------------------
    integer ii;
    always @(posedge clk) begin
        if (rst) begin
            phase <= P_IDLE;
            busy <= 1'b0;
            done <= 1'b0;
            scaling_s <= 5'd0;
            svalid <= {MUL_LAT{1'b0}};
            mvalid <= {MUL_LAT{1'b0}};
            fin <= 1'b0;
            qpre_v <= 1'b0;
            nraw_v <= 1'b0;
        end else begin
            svalid <= {svalid[MUL_LAT-2:0], issuing};
            mvalid <= {mvalid[MUL_LAT-2:0], m_issue};
            fin <= 1'b0;
            qpre_v <= 1'b0;
            nraw_v <= 1'b0;

            // issue side of the scalar phases
            if (issuing) begin
                issued <= issued + 6'd1;
                if (it_j == NCOV - 1) begin
                    it_j <= 3'd0;
                    it_t <= it_t + 3'd1;
                end else begin
                    it_j <= it_j + 3'd1;
                end
            end

            // post-processing one cycle after a result
            if (fin)    eta[fin_t] <= (eta_full > ETA_HI) ? ETA_HI[31:0] : (eta_full < ETA_LO) ? ETA_LO[31:0] : eta_full[31:0];
            if (qpre_v) q[qpre_i] <= qpre >>> exp_shift;
            if (nraw_v) scaling_s <= s_next;

            // receive side of the scalar phases
            if (s_out_valid) begin
                received <= received + 6'd1;
                case (phase)
                    P_STD:
                        z[received[2:0]] <= (std_v > Z_MAX) ? Z_MAX[31:0] : (std_v < -Z_MAX) ? -Z_MAX[31:0] : std_v[31:0];
                    P_ETA:
                        if (rc_j == NCOV - 1) begin
                            acc_fin <= acc + sp64;
                            fin <= 1'b1;
                            fin_t <= rc_t;
                            acc <= next_alpha <<< 16;
                            rc_j <= 3'd0;
                            rc_t <= rc_t + 3'd1;
                        end else begin
                            acc <= acc + sp64;
                            rc_j <= rc_j + 3'd1;
                        end
                    P_EXP1: begin
                        kexp[received[2:0]] <= exp_y >>> 16;
                        frac[received[2:0]] <= exp_y[9:0];
                        lo[received[2:0]]   <= pw_lo;
                        dlo[received[2:0]]  <= pw_hi - pw_lo;
                    end
                    P_EXP2: begin
                        qpre   <= lo[received[2:0]] + (sp64 >>> 10);
                        qpre_i <= received[2:0];
                        qpre_v <= 1'b1;
                    end
                    P_NORM: begin
                        nraw   <= sp64 >>> 24;
                        nraw_v <= 1'b1;
                    end
                    P_BLD:
                        bq[received[2:0]] <= sp64 >>> (6'd10 + scaling_s);
                    default: ;
                endcase
            end

            // phase sequencing
            case (phase)
            P_IDLE: if (start) begin
                for (ii = 0; ii < NCOV; ii = ii + 1) x[ii] <= x_in[ii];
                dt_r <= dt;
                busy <= 1'b1;
                done <= 1'b0;
                phase <= P_STD;
                n_items <= NCOV;
                issued <= 6'd0; received <= 6'd0;
                it_t <= 3'd0; it_j <= 3'd0;
                drain <= 2'd2;
            end

            P_STD, P_ETA, P_EXP1, P_EXP2, P_NORM, P_BLD: begin
                // a phase ends when every result is in and the post-processing
                // registers have had `drain` cycles to settle
                if (received == n_items && !s_out_valid) begin
                    if (drain != 2'd0) drain <= drain - 2'd1;
                    else begin
                        issued <= 6'd0; received <= 6'd0;
                        it_t <= 3'd0; it_j <= 3'd0;
                        rc_t <= 3'd0; rc_j <= 3'd0;
                        drain <= 2'd2;
                        case (phase)
                            P_STD:  begin phase <= P_ETA;  n_items <= NCOV * NTRANS; acc <= p_alpha(3'd0) <<< 16; end
                            P_ETA:  begin phase <= P_EXP1; n_items <= NTRANS; end
                            P_EXP1: begin phase <= P_EXP2; n_items <= NTRANS; end
                            P_EXP2: begin phase <= P_NORM; n_items <= 6'd1;   end
                            P_NORM: begin phase <= P_BLD;  n_items <= NTRANS; end
                            default: phase <= P_ASM;
                        endcase
                    end
                end
            end

            P_ASM: begin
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
                mrecv <= 2'd0;
                mstep <= M_ISSUE;
                phase <= P_MM;
            end

            P_MM: case (mstep)
                // issue the three partial products of X T, one per cycle
                M_ISSUE: begin
                    if (mi == 2'd2) begin
                        mi <= 2'd0;
                        mstep <= M_WAIT;
                    end else begin
                        mi <= mi + 2'd1;
                    end
                end
                M_WAIT: if (m_out_valid) begin
                    if (mrecv == 2'd2) begin
                        mrecv <= 2'd0;
                        mstep <= M_RESULT;
                    end else begin
                        mrecv <= mrecv + 2'd1;
                    end
                end
                // macc holds X T (Q2.30 after >>> 30)
                M_RESULT: begin
                    if (squaring) begin
                        for (ii = 0; ii < 9; ii = ii + 1) T[ii] <= m_scaled[ii];
                        if (sq + 5'd1 == scaling_s) phase <= P_DONE;
                        else begin
                            sq <= sq + 5'd1;
                            mstep <= M_ISSUE;
                        end
                    end else begin
                        mstep <= M_SCALE;           // Taylor: multiply by 1/k
                    end
                end
                M_SCALE: mstep <= M_SWAIT;
                M_SWAIT: if (m_out_valid) begin
                    // T = I + (B T) / k
                    for (ii = 0; ii < 9; ii = ii + 1)
                        T[ii] <= ((ii % 4 == 0) ? ONE_P : 32'sd0) + (mprod[ii] >>> 30);
                    if (k == 4'd1) begin
                        if (scaling_s == 5'd0) phase <= P_DONE;
                        else begin
                            squaring <= 1'b1;
                            mstep <= M_ISSUE;
                        end
                    end else begin
                        k <= k - 4'd1;
                        mstep <= M_ISSUE;
                    end
                end
                default: mstep <= M_ISSUE;
            endcase

            P_DONE: begin
                busy <= 1'b0;
                done <= 1'b1;
                phase <= P_IDLE;
            end

            default: phase <= P_IDLE;
            endcase
        end
    end

endmodule
