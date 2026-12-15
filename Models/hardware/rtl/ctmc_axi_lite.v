// =============================================================================
// ctmc_axi_lite: AXI4-Lite slave around ctmc_core, for the Zynq PS (or any master)
// =============================================================================
// Register map (byte offsets, 32-bit registers):
//   0x00  CTRL      W   bit 0: write 1 to start a forecast (ignored while busy)
//   0x04  STATUS    R   bit 0: done, bit 1: busy
//   0x08  DT        RW  horizon in years, Q16.16
//   0x0C  SCALING   R   scaling exponent s used by the last forecast
//   0x10  X0..X7    RW  covariates, Q16.16 (0x10, 0x14, ..., 0x2C), order as in ctmc_params.vh
//   0x30  CYCLES    R   clock cycles taken by the last forecast
//   0x40  P00..P22  R   transition matrix, Q2.30, row-major (0x40, 0x44, ..., 0x60)
//   0x7C  MODEL_ID  R   first 32 bits of the model's sha256
// =============================================================================
`timescale 1ns / 1ps

module ctmc_axi_lite (
    input  wire        s_axi_aclk,
    input  wire        s_axi_aresetn,
    // write address / data / response
    input  wire [6:0]  s_axi_awaddr,
    input  wire        s_axi_awvalid,
    output reg         s_axi_awready,
    input  wire [31:0] s_axi_wdata,
    input  wire [3:0]  s_axi_wstrb,
    input  wire        s_axi_wvalid,
    output reg         s_axi_wready,
    output reg  [1:0]  s_axi_bresp,
    output reg         s_axi_bvalid,
    input  wire        s_axi_bready,
    // read address / data
    input  wire [6:0]  s_axi_araddr,
    input  wire        s_axi_arvalid,
    output reg         s_axi_arready,
    output reg  [31:0] s_axi_rdata,
    output reg  [1:0]  s_axi_rresp,
    output reg         s_axi_rvalid,
    input  wire        s_axi_rready
);

    `include "ctmc_params.vh"

    wire clk = s_axi_aclk;
    wire rst = ~s_axi_aresetn;

    reg  [31:0] x_reg [0:7];
    reg  [31:0] dt_reg;
    reg         start_pulse;
    reg  [31:0] cycles, cycle_count;

    wire        busy, done;
    wire [4:0]  scaling_s;
    wire [9*32-1:0] p_flat;
    wire [8*32-1:0] x_flat = {x_reg[7], x_reg[6], x_reg[5], x_reg[4],
                              x_reg[3], x_reg[2], x_reg[1], x_reg[0]};

    ctmc_core core (
        .clk(clk), .rst(rst), .start(start_pulse),
        .x_flat(x_flat), .dt(dt_reg),
        .busy(busy), .done(done), .p_flat(p_flat), .scaling_s(scaling_s)
    );

    // cycle counter: from the start pulse to done
    always @(posedge clk) begin
        if (rst) begin
            cycles <= 32'd0;
            cycle_count <= 32'd0;
        end else if (start_pulse) begin
            cycle_count <= 32'd1;
        end else if (busy) begin
            cycle_count <= cycle_count + 32'd1;
        end else if (done && cycle_count != 32'd0) begin
            cycles <= cycle_count;
            cycle_count <= 32'd0;
        end
    end

    // ---- write channel: accept address and data together, then respond ----
    integer bi;
    function [31:0] apply_strobe(input [31:0] old, input [31:0] data, input [3:0] strb);
        begin
            for (bi = 0; bi < 4; bi = bi + 1)
                apply_strobe[bi*8 +: 8] = strb[bi] ? data[bi*8 +: 8] : old[bi*8 +: 8];
        end
    endfunction

    // X0 is word 4 (0x10): register index = word - 4
    wire [4:0] x_wword  = s_axi_awaddr[6:2] - 5'h04;
    wire [2:0] x_windex = x_wword[2:0];

    integer xi;
    always @(posedge clk) begin
        if (rst) begin
            s_axi_awready <= 1'b0;
            s_axi_wready  <= 1'b0;
            s_axi_bvalid  <= 1'b0;
            s_axi_bresp   <= 2'b00;
            start_pulse   <= 1'b0;
            dt_reg        <= 32'd0;
            for (xi = 0; xi < 8; xi = xi + 1) x_reg[xi] <= 32'd0;
        end else begin
            start_pulse <= 1'b0;
            s_axi_awready <= 1'b0;
            s_axi_wready  <= 1'b0;

            if (s_axi_bvalid && s_axi_bready)
                s_axi_bvalid <= 1'b0;

            if (s_axi_awvalid && s_axi_wvalid && !s_axi_awready && !s_axi_bvalid) begin
                s_axi_awready <= 1'b1;
                s_axi_wready  <= 1'b1;
                s_axi_bvalid  <= 1'b1;
                s_axi_bresp   <= 2'b00;
                case (s_axi_awaddr[6:2])
                    5'h00: if (s_axi_wstrb[0] && s_axi_wdata[0] && !busy) start_pulse <= 1'b1;
                    5'h02: dt_reg <= apply_strobe(dt_reg, s_axi_wdata, s_axi_wstrb);
                    5'h04, 5'h05, 5'h06, 5'h07, 5'h08, 5'h09, 5'h0A, 5'h0B:
                        x_reg[x_windex] <= apply_strobe(x_reg[x_windex], s_axi_wdata, s_axi_wstrb);
                    default: ;   // read-only or unmapped: write ignored, OKAY response
                endcase
            end
        end
    end

    // ---- read channel ----
    wire [4:0] rword = s_axi_araddr[6:2];
    wire [4:0] x_rword = rword - 5'h04;
    reg  [31:0] rmux;
    always @* begin
        case (rword)
            5'h01: rmux = {30'd0, busy, done};
            5'h02: rmux = dt_reg;
            5'h03: rmux = {27'd0, scaling_s};
            5'h04, 5'h05, 5'h06, 5'h07, 5'h08, 5'h09, 5'h0A, 5'h0B: rmux = x_reg[x_rword[2:0]];
            5'h0C: rmux = cycles;
            5'h10, 5'h11, 5'h12, 5'h13, 5'h14, 5'h15, 5'h16, 5'h17, 5'h18:
                rmux = p_flat[(rword - 5'h10) * 32 +: 32];
            5'h1F: rmux = MODEL_ID;
            default: rmux = 32'd0;
        endcase
    end

    always @(posedge clk) begin
        if (rst) begin
            s_axi_arready <= 1'b0;
            s_axi_rvalid  <= 1'b0;
            s_axi_rresp   <= 2'b00;
            s_axi_rdata   <= 32'd0;
        end else begin
            s_axi_arready <= 1'b0;
            if (s_axi_rvalid && s_axi_rready)
                s_axi_rvalid <= 1'b0;
            if (s_axi_arvalid && !s_axi_arready && !s_axi_rvalid) begin
                s_axi_arready <= 1'b1;
                s_axi_rvalid  <= 1'b1;
                s_axi_rresp   <= 2'b00;
                s_axi_rdata   <= rmux;
            end
        end
    end

endmodule
