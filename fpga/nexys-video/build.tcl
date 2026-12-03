# Invoke in an empty directory under build/. argv: trusted emitter output, copy for synthesis.
set board [file dirname [file normalize [info script]]]
set root [file normalize [file join $board ../..]]
set out [pwd]
if {![string match "[file normalize [file join $root build]]/*" [file normalize $out]]} {
    error "Run Vivado from a directory under build/"
}
if {$argc != 2} {error "Expected reference emission directory and synthesis input directory"}
lassign $argv reference emission
set emission [file normalize $emission]
exec python [file join $board verify.py] $reference $emission
set_part xc7a200tsbg484-1
set_param general.maxThreads 8
puts "Deadhorse Nexys Video: [version -short], [get_property PART [current_project]]"
file mkdir build/t36/rom
file copy -force [file join $root build/t36/rom/rom.hex] build/t36/rom/rom.hex
read_verilog -sv [file join $emission dm_pkg.sv]
set list [open [file join $emission filelist.f] r]
foreach relative [split [read $list] "\n"] {
    set relative [string trim $relative]
    if {$relative eq "" || [file tail $relative] eq "dm_pkg.sv" || [string match "verification/*" $relative]} {continue}
    read_verilog -sv [file join $emission $relative]
}
close $list
read_verilog -sv [list [file join $board cells FpgaClockGateCell.sv] \
    [file join $root phys/gf180-ws-1x1/chip_pad_feedback.sv] \
    [file join $root phys/gf180-ws-1x1/chip_core.sv] [file join $board top.sv]]
read_xdc [file join $board board.xdc]
synth_design -top nexys_video_top -part xc7a200tsbg484-1 -flatten_hierarchy none -max_bram 0 \
    -verilog_define DEADHORSE_PAD_TEST -verilog_define SYNTHESIS -verilog_define ENABLE_INITIAL_MEM_
write_checkpoint synth.dcp
report_utilization -file synth-utilization.rpt
source [file join $board timing.xdc]
opt_design
place_design
phys_opt_design
route_design
source [file join $board control_hold.tcl]
write_checkpoint routed.dcp
set checkpoint [file normalize routed.dcp]
source [file join $board qualify.tcl]
write_bitstream nexys-video.bit
puts [exec python [file join $board bringup bitfile.py] publish [file normalize nexys-video.bit] $checkpoint]
