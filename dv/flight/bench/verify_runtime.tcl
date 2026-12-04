# Recheck the extra CPU SRAM on a saved routed design.
if {$argc != 1} {error "expected the routed FW14 checkpoint"}
open_checkpoint [file normalize [lindex $argv 0]]
if {![report_route_status -boolean_check ROUTED_FULLY]} {error "incomplete routing"}
proc one {objects} {
    if {[llength $objects] != 1} {error "expected one object, got $objects"}
    return [lindex $objects 0]
}
set ram core/soc/digital/flight_runtime_ram
source [file join [file dirname [info script]] runtime_paths.tcl]
