# 100 MHz AXI clock (typical Zynq FCLK_CLK0)
create_clock -period 10.000 -name aclk [get_ports s_axi_aclk]
