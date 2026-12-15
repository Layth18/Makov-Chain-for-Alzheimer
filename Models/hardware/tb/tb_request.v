// =============================================================================
// Request driver: runs forecasts on the accelerator exactly as the Zynq CPU would
// =============================================================================
// Used by alzmarkov.chip when no FPGA board is attached. Every request goes
// through the AXI4-Lite register interface only (write X0..X7 and DT, start,
// poll STATUS, read P00..P22), so the software side is the same as with a board.
//
//   vvp -n tb_request.vvp +req=<file>
//
// <file>: one request per line, 9 hex words = 8 covariates (Q16.16), dt (Q16.16).
// Output: one line per request:
//   RESULT <P00> ... <P22> <cycles> <scaling> <model_id>     (hex words, Q2.30)
// =============================================================================
`timescale 1ns / 1ps

module tb_request;

    reg clk = 1'b0;
    always #5 clk = ~clk;                       // 100 MHz

    reg         aresetn = 1'b0;
    reg  [6:0]  awaddr, araddr;
    reg         awvalid = 0, wvalid = 0, bready = 0, arvalid = 0, rready = 0;
    reg  [31:0] wdata;
    wire        awready, wready, bvalid, arready, rvalid;
    wire [1:0]  bresp, rresp;
    wire [31:0] rdata;

    ctmc_axi_lite accel (
        .s_axi_aclk(clk), .s_axi_aresetn(aresetn),
        .s_axi_awaddr(awaddr), .s_axi_awvalid(awvalid), .s_axi_awready(awready),
        .s_axi_wdata(wdata), .s_axi_wstrb(4'hF), .s_axi_wvalid(wvalid), .s_axi_wready(wready),
        .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),
        .s_axi_araddr(araddr), .s_axi_arvalid(arvalid), .s_axi_arready(arready),
        .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid), .s_axi_rready(rready)
    );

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

    reg [1023:0] path;
    integer fd, n, i;
    reg [31:0] word [0:8];
    reg [31:0] status, got, cycles, scaling, model_id;

    initial begin
        if (!$value$plusargs("req=%s", path)) begin
            $display("ERROR: missing +req=<file>");
            $finish;
        end
        fd = $fopen(path, "r");
        if (fd == 0) begin
            $display("ERROR: cannot open request file");
            $finish;
        end

        repeat (3) @(posedge clk);
        aresetn = 1'b1;
        repeat (2) @(posedge clk);

        n = $fscanf(fd, "%h %h %h %h %h %h %h %h %h",
                    word[0], word[1], word[2], word[3], word[4], word[5], word[6], word[7], word[8]);
        while (n == 9) begin
            for (i = 0; i < 8; i = i + 1) axi_write(7'h10 + 4*i, word[i]);
            axi_write(7'h08, word[8]);
            axi_write(7'h00, 32'd1);
            status = 0;
            while (!status[0]) axi_read(7'h04, status);
            $write("RESULT");
            for (i = 0; i < 9; i = i + 1) begin
                axi_read(7'h40 + 4*i, got);
                $write(" %h", got);
            end
            axi_read(7'h30, cycles);
            axi_read(7'h0C, scaling);
            axi_read(7'h7C, model_id);
            $display(" %h %h %h", cycles, scaling, model_id);
            n = $fscanf(fd, "%h %h %h %h %h %h %h %h %h",
                        word[0], word[1], word[2], word[3], word[4], word[5], word[6], word[7], word[8]);
        end
        $fclose(fd);
        $display("DONE");
        $finish;
    end

endmodule
