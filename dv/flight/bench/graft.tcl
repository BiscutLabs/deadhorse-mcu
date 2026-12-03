# Run in a fresh build directory with the read-only flash hex in cwd.
if {$argc != 3} {error "Expected emitted peer directory, released DCP, released BIT"}
lassign $argv emit baseline release
set helper [file dirname [file normalize [info script]]]
set board [file normalize [file join $helper ../../../fpga/nexys-video]]
set root [file normalize [file join $board ../..]]
set baseline [file normalize $baseline]
if {![string match "[file normalize $root/build]/*" [file normalize [pwd]]]} {error "build directory required"}
puts [exec python -B [file join $helper verify_inputs.py] [pwd] $baseline $release]
set_part xc7a200tsbg484-1
read_verilog -sv [glob -directory $emit *.sv]
synth_design -top BenchNor -part xc7a200tsbg484-1 -mode out_of_context -verilog_define ENABLE_INITIAL_MEM_
write_checkpoint peer.dcp
close_project
open_checkpoint $baseline
proc one {things} {
    if {[llength $things] != 1} {error "Expected one object: $things"}
    return [lindex $things 0]
}
set inst flight_bench_nor
create_cell -reference BenchNor -black_box $inst
foreach name {clk cs csDisabled sclk mosi externalDq1} {create_pin -direction IN $inst/$name}
create_pin -direction OUT $inst/miso
read_checkpoint -cell $inst -strict peer.dcp
foreach {src sink} {
    raw_buf/O clk
    {pad[23].io/I} cs
    {pad[23].io/T} csDisabled
    {pad[18].io/I} sclk
    {pad[19].io/I} mosi
    {pad[20].io/O} externalDq1
} {
    set pin [one [get_pins $src]]
    set net [one [get_nets -of_objects $pin]]
    connect_net -net $net -objects [one [get_pins $inst/$sink]]
}
set input [one [get_pins {core/bidir_in[20]}]]
set physical [one [get_nets -of_objects $input]]
if {$physical ne [one [get_nets -of_objects [get_pins {pad[20].io/O}]]]} {error "unexpected DQ1 fabric input"}
disconnect_net -net $physical -objects $input
set response [create_net flight_bench_miso]
connect_net -net $response -objects [list $input [one [get_pins $inst/miso]]]
place_design
route_design -preserve
report_route_status -file bench-route.rpt
if {![report_route_status -boolean_check ROUTED_FULLY]} {error "bench routing incomplete"}
write_checkpoint bench-routed.dcp
set checkpoint [file normalize bench-routed.dcp]
source [file join $board qualify.tcl]
write_bitstream flight-bench.bit
puts [exec python [file join $board bringup bitfile.py] publish [file normalize flight-bench.bit] $checkpoint]
