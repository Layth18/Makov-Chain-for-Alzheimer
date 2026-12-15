// =============================================================================
// Testbench: ctmc_core and ctmc_axi_lite against the Python golden model
// =============================================================================
// golden_vectors.mem is written by `python -m alzmarkov.hardware`: one line per
// vector, 18 hex words = 8 covariates, dt, then the 9 expected outputs.
// Every output must match the Python fixed-point reference bit for bit.
//
//   iverilog -g2005 -I ../rtl -I . -o sim.vvp tb_ctmc.v ../rtl/ctmc_core.v ../rtl/ctmc_axi_lite.v
//   vvp sim.vvp
// =============================================================================
`timescale 1ns / 1ps

module tb_ctmc;

    `include "golden_count.vh"
    localparam WORDS = 18;
    localparam AXI_VECTORS = 5;

    reg clk = 1'b0;
    always #5 clk = ~clk;                       // 100 MHz

    reg [31:0] golden [0:N_VECTORS*WORDS-1];
    initial $readmemh("golden_vectors.mem", golden);

    // ---- core under test ----------------------------------------------------
    reg               rst = 1'b1;
    reg               start = 1'b0;
    reg  [8*32-1:0]   x_flat;
    reg  signed [31:0] dt;
    wire              busy, done;
    wire [9*32-1:0]   p_flat;
    wire [4:0]        scaling_s;

    ctmc_core dut (
        .clk(clk), .rst(rst), .start(start), .x_flat(x_flat), .dt(dt),
        .busy(busy), .done(done), .p_flat(p_flat), .scaling_s(scaling_s)
    );

    // ---- AXI wrapper under test ---------------------------------------------
    reg         aresetn = 1'b0;
    reg  [6:0]  awaddr, araddr;
    reg         awvalid = 0, wvalid = 0, bready = 0, arvalid = 0, rready = 0;
    reg  [31:0] wdata;
    wire        awready, wready, bvalid, arready, rvalid;
    wire [1:0]  bresp, rresp;
    wire [31:0] rdata;

    ctmc_axi_lite axi_dut (
        .s_axi_aclk(clk), .s_axi_aresetn(aresetn),
        .s_axi_awaddr(awaddr), .s_axi_awvalid(awvalid), .s_axi_awready(awready),
        .s_axi_wdata(wdata), .s_axi_wstrb(4'hF), .s_axi_wvalid(wvalid), .s_axi_wready(wready),
        .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),
        .s_axi_araddr(araddr), .s_axi_arvalid(arvalid), .s_axi_arready(arready),
        .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid), .s_axi_rready(rready)
    );

    // Bus tasks sample at the falling edge, where every registered signal is stable.
    task axi_write(input [6:0] addr, input [31:0] data);
        begin
            @(negedge clk);
            awaddr = addr; wdata = data; awvalid = 1; wvalid = 1; bready = 1;
            @(negedge clk);
            while (!awready) @(negedge clk);
            awvalid = 0; wvalid = 0;
            while (!bvalid) @(negedge clk);
            @(negedge clk); bready = 0;
        end
    endtask

    task axi_read(input [6:0] addr, output [31:0] data);
        begin
            @(negedge clk);
            araddr = addr; arvalid = 1; rready = 1;
            @(negedge clk);
            while (!arready) @(negedge clk);
            arvalid = 0;
            while (!rvalid) @(negedge clk);
            data = rdata;
            @(negedge clk); rready = 0;
        end
    endtask

    // ---- test sequence ------------------------------------------------------
    integer v, i, errors, axi_errors, cycles, max_cycles, total_cycles;
    reg [31:0] expect_word, got, status;

    initial begin
        errors = 0; axi_errors = 0; max_cycles = 0; total_cycles = 0;
        repeat (3) @(posedge clk);
        rst = 1'b0;

        for (v = 0; v < N_VECTORS; v = v + 1) begin
            for (i = 0; i < 8; i = i + 1) x_flat[i*32 +: 32] = golden[v*WORDS + i];
            dt = golden[v*WORDS + 8];
            @(negedge clk); start = 1'b1;
            @(negedge clk); start = 1'b0;
            cycles = 1;
            while (!done) begin @(posedge clk); cycles = cycles + 1; end
            total_cycles = total_cycles + cycles;
            if (cycles > max_cycles) max_cycles = cycles;
            for (i = 0; i < 9; i = i + 1) begin
                expect_word = golden[v*WORDS + 9 + i];
                if (p_flat[i*32 +: 32] !== expect_word) begin
                    if (errors < 10)
                        $display("MISMATCH vector %0d P[%0d]: rtl=%h expected=%h (s=%0d)",
                                 v, i, p_flat[i*32 +: 32], expect_word, scaling_s);
                    errors = errors + 1;
                end
            end
        end
        $display("core: %0d vectors, %0d mismatching words, cycles max %0d, mean %0d",
                 N_VECTORS, errors, max_cycles, total_cycles / N_VECTORS);

        // same vectors through the AXI4-Lite register interface
        aresetn = 1'b1;
        repeat (2) @(posedge clk);
        for (v = 0; v < AXI_VECTORS; v = v + 1) begin
            for (i = 0; i < 8; i = i + 1) axi_write(7'h10 + 4*i, golden[v*WORDS + i]);
            axi_write(7'h08, golden[v*WORDS + 8]);
            axi_write(7'h00, 32'd1);
            status = 0;
            while (!status[0]) axi_read(7'h04, status);
            for (i = 0; i < 9; i = i + 1) begin
                axi_read(7'h40 + 4*i, got);
                if (got !== golden[v*WORDS + 9 + i]) axi_errors = axi_errors + 1;
            end
        end
        axi_read(7'h30, got);
        $display("axi : %0d vectors, %0d mismatching words, last run %0d cycles", AXI_VECTORS, axi_errors, got);
        axi_read(7'h7C, got);
        $display("axi : MODEL_ID = %h", got);

        if (errors == 0 && axi_errors == 0) $display("PASS");
        else $display("FAIL");
        $finish;
    end

    initial begin
        #50_000_000;
        $display("FAIL: timeout");
        $finish;
    end

endmodule
