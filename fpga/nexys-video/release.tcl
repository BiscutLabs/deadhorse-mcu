# Requalify a previously routed candidate in a fresh build directory. Reports
# and the bitstream come from the same opened checkpoint.
set board [file dirname [file normalize [info script]]]
set products [file normalize [file join $board ../../build]]
set out [file normalize [pwd]]
if {$argc ni {1 2} || ![string match "$products/*" $out]} {
    error "Run from a fresh build directory and supply the routed checkpoint and optional main SRAM KiB (16 or 32)"
}
set mainRamKiB [expr {$argc == 2 ? [lindex $argv 1] : 16}]
if {$mainRamKiB ni {16 32}} {error "Unsupported main SRAM size: $mainRamKiB KiB"}
set checkpoint [file normalize [lindex $argv 0]]
if {![string match "$products/*" $checkpoint] || ![file isfile $checkpoint] ||
    [file exists qualification] || [file exists nexys-video.bit]} {
    error "Expected an existing build checkpoint and a fresh output directory"
}
open_checkpoint $checkpoint
if {[get_property PART [current_design]] ne "xc7a200tsbg484-1" ||
    [get_property TOP [current_design]] ne "nexys_video_top"} {
    error "Unexpected routed design or part"
}
source [file join $board qualify.tcl]
write_bitstream nexys-video.bit
puts [exec python [file join $board bringup bitfile.py] publish [file normalize nexys-video.bit] $checkpoint]
