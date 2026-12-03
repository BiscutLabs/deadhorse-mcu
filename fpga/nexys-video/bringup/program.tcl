# Volatile configuration on the single attached Nexys Video.
if {$argc != 1} {error "Supply the qualified nexys-video.bit path"}
set bit [file normalize [lindex $argv 0]]
if {![file isfile $bit]} {error "Missing bitstream: $bit"}
puts [exec python [file join [file dirname [file normalize [info script]]] bitfile.py] verify $bit]
open_hw_manager
connect_hw_server
open_hw_target
set devices [get_hw_devices -filter {PART == xc7a200t}]
if {[llength $devices] != 1} {error "Expected one connected XC7A200T, found $devices"}
set dev [lindex $devices 0]
set_property PROGRAM.FILE $bit $dev
program_hw_devices $dev
refresh_hw_device $dev
close_hw_manager
