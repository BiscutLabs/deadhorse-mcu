if {$argc != 1} {error "expected a routed Ethernet checkpoint"}
set checkpoint [file normalize [lindex $argv 0]]
set here [file dirname [file normalize [info script]]]
set board [file normalize [file join $here ../../../../fpga/nexys-video]]
open_checkpoint $checkpoint
if {![report_route_status -boolean_check ROUTED_FULLY]} {error "incomplete route"}
source [file join $here io_check.tcl]
set mainRamKiB 32
set gazeboStream 1
set gazeboReloadable 1
source [file join $board qualify.tcl]
write_bitstream flight-bench.bit
puts [exec python -B [file join $board bringup bitfile.py] publish [file normalize flight-bench.bit] $checkpoint]
