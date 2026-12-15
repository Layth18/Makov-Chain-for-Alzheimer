# Synthesis + implementation of the CTMC accelerator (non-project mode).
#
#   vivado -mode batch -source build.tcl          (from Models/hardware/vivado/)
#
# Builds ctmc_axi_lite out of context: it is an AXI4-Lite peripheral meant to sit
# behind the Zynq PS interconnect, so its bus signals are not package pins.
# Reports go to ./reports/.

set part    xc7z020clg400-1
set here    [file dirname [file normalize [info script]]]
set rtl     [file join $here .. rtl]
set reports [file join $here reports]
file mkdir $reports

read_verilog [list [file join $rtl pipe_mul.v] [file join $rtl ctmc_core.v] [file join $rtl ctmc_axi_lite.v]]
read_xdc -mode out_of_context [file join $here ctmc.xdc]

synth_design -top ctmc_axi_lite -part $part -mode out_of_context -include_dirs [list $rtl]
report_utilization    -file [file join $reports utilization_synth.rpt]

opt_design
place_design
phys_opt_design
route_design

report_utilization    -file [file join $reports utilization_routed.rpt]
report_timing_summary -file [file join $reports timing_routed.rpt] -max_paths 5
report_power          -file [file join $reports power_routed.rpt]
report_drc            -file [file join $reports drc_routed.rpt]

set wns [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]]
puts "RESULT: worst setup slack = $wns ns"
