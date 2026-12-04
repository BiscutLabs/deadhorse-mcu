# Invoke in an empty directory under build/. argv: trusted emitter output, copy for synthesis.
set board [file dirname [file normalize [info script]]]
set root [file normalize [file join $board ../..]]
set out [pwd]
if {![string match "[file normalize [file join $root build]]/*" [file normalize $out]]} {
    error "Run Vivado from a directory under build/"
}
if {$argc ni {2 3 5}} {error "Expected two emissions, optional main SRAM KiB, and for 32 KiB its ROM and placement checkpoint"}
lassign $argv reference emission mainRamKiB rom placementReference
if {$argc == 2} {set mainRamKiB 16}
if {$mainRamKiB ni {16 32}} {error "Unsupported main SRAM size: $mainRamKiB KiB"}
if {$mainRamKiB == 32} {
    if {$argc != 5 || ![file isfile $placementReference] || [file pathtype $rom] ne "relative" ||
        [lindex [file split $rom] 0] ne "build" || ".." in [file split $rom] ||
        ![string match "[file normalize [file join $root build]]/*" [file normalize [file join $root $rom]]]} {
        error "Expected an existing placement guide and a repository-relative ROM initializer inside build/ for the 32 KiB profile"
    }
} else {
    if {$argc == 5} {error "The 16 KiB profile uses its production ROM and placement flow"}
    set rom build/t36/rom/rom.hex
}
set emission [file normalize $emission]
exec python [file join $board verify.py] $reference $emission
set_part xc7a200tsbg484-1
set_param general.maxThreads 8
puts "Deadhorse Nexys Video: [version -short], [get_property PART [current_project]]"
file mkdir [file dirname $rom]
file copy -force [file join $root $rom] $rom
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
if {$placementReference ne ""} {
    close_project
    set_param general.maxThreads 6
    open_checkpoint synth.dcp
}
source [file join $board timing.xdc]
opt_design
if {$placementReference ne ""} {read_checkpoint -incremental $placementReference}
place_design
if {$placementReference ne ""} {report_incremental_reuse -file placement-reuse.rpt}
phys_opt_design
route_design
source [file join $board control_hold.tcl]
if {$placementReference ne ""} {
    write_checkpoint guided.dcp
    close_project
    open_checkpoint guided.dcp
    set sys core/soc/digital/subsystem
    route_control_hold $board [list $sys/liteRequestMain_pending_reg/C] [list $sys/haltLite_q/metastable_reg/D]
} else {
    route_base_control_hold $board
}
write_checkpoint routed.dcp
set checkpoint [file normalize routed.dcp]
source [file join $board qualify.tcl]
write_bitstream nexys-video.bit
puts [exec python [file join $board bringup bitfile.py] publish [file normalize nexys-video.bit] $checkpoint]
