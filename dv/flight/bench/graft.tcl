# Run in a fresh build directory with the read-only flash hex in cwd.
if {$argc ni {3 4 5}} {error "Expected peer emission, base DCP, base bitstream and optional SRAM profile"}
lassign $argv emit baseline release ramEmit overlap
if {$argc == 5 && ($ramEmit ne "--unified-sram" || $overlap ne "--await-base-release")} {
    error "Only a unified SRAM build can overlap base qualification"
}
set helper [file dirname [file normalize [info script]]]
set board [file normalize [file join $helper ../../../fpga/nexys-video]]
set root [file normalize [file join $board ../..]]
set baseline [file normalize $baseline]
if {![string match "[file normalize $root/build]/*" [file normalize [pwd]]]} {error "build directory required"}
set options {}
if {$ramEmit eq "--unified-sram"} {
    set ramEmit ""
    set mainRamKiB 32
    lappend options --unified-sram
} elseif {$ramEmit ne ""} {lappend options --runtime-ram}
set verify [list python -B [file join $helper verify_inputs.py] [pwd] $baseline $release {*}$options]
set snapshot [list {*}$verify --snapshot --emission $emit]
if {$ramEmit ne ""} {lappend snapshot --emission $ramEmit}
set originalInputs [exec {*}$snapshot]
if {$overlap eq ""} {puts [exec {*}$verify]}
set_part xc7a200tsbg484-1
read_verilog -sv [glob -directory $emit *.sv]
synth_design -top BenchNor -part xc7a200tsbg484-1 -mode out_of_context -verilog_define ENABLE_INITIAL_MEM_
write_checkpoint peer.dcp
close_project
if {$ramEmit ne ""} {
    set_part xc7a200tsbg484-1
    read_verilog -sv [glob -directory $ramEmit *.sv]
    synth_design -top BenchRuntimeRam -part xc7a200tsbg484-1 -mode out_of_context
    write_checkpoint runtime-ram.dcp
    close_project
}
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
if {$ramEmit ne ""} {source [file join $helper runtime_bank.tcl]}
place_design
route_design -preserve
report_route_status -file bench-route.rpt
if {![report_route_status -boolean_check ROUTED_FULLY]} {error "bench routing incomplete"}
if {$ramEmit ne ""} {source [file join $helper runtime_paths.tcl]}
write_checkpoint bench-routed.dcp
set checkpoint [file normalize bench-routed.dcp]
source [file join $board qualify.tcl]
if {$overlap ne ""} {
    set deadline [expr {[clock seconds] + 3600}]
    set receipt "${release}.json"
    while {(![file exists $receipt] || [file size $receipt] == 0) && [clock seconds] < $deadline} {after 1000}
}
# Always bind the checked base and the exact files used before writing a bitstream.
puts [exec {*}$verify]
if {[exec {*}$snapshot] ne $originalInputs} {error "Graft inputs changed during implementation"}
write_bitstream flight-bench.bit
puts [exec python [file join $board bringup bitfile.py] publish [file normalize flight-bench.bit] $checkpoint]
