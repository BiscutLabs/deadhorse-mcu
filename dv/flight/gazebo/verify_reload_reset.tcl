# Reopen the physical image without the implementation CDC timing exceptions.
if {$argc!=1} {error "Expected a routed reloadable FPGA fixture"}
open_checkpoint [file normalize [lindex $argv 0]]
if {![report_route_status -boolean_check ROUTED_FULLY]} {error "Incomplete reloadable image route"}
proc unique {xs} {if {[llength $xs]!=1} {error "Expected one physical object: $xs"};return [lindex $xs 0]}
proc pin {name} {return [unique [get_pins -quiet $name]]}
proc driver {name} {
    return [unique [get_pins -leaf -of_objects [get_nets -segments -of_objects [pin $name]] -filter {DIRECTION == OUT}]]
}
set hold gazebo_hil/extraEvent_imageLoader/held_reg
set cap {button[1].captured_reg}
if {[driver gazebo_cold_request/I1] ne "$hold/Q" || [driver $cap/PRE] ne "gazebo_cold_request/O" ||
    [string tolower [get_property INIT [get_cells gazebo_cold_request]]] ne "4'he" ||
    [get_property REF_NAME [get_cells $hold]] ni {FDRE FDSE} ||
    [driver $hold/C] ne "raw_buf/O" || [driver $cap/C] ne "por_buf/O" ||
    [get_property IS_C_INVERTED [get_cells $cap]] ni {1 TRUE 1'b1}} {error "Unexpected cold-request launch or capture topology"}
reset_timing
config_timing_analysis -enable_preset_clear_arcs true
create_clock -name board100 -period 10.000 [get_ports sysclk]
# The phase proof establishes a /48 reference. Launch every raw edge and
# capture on its falling edge. Recovery and removal are checked independently.
create_generated_clock -name por -source [pin por_level_reg/C] -edges {47 95 143} [pin por_buf/O]
set f [open reset-timing.tsv w]
puts $f "role\tdelay\tlaunch\tendpoint\tfrom\tto\trequirement_ns\tslack_ns"
foreach delay {max min} {
    set path [unique [get_timing_paths -from [pin $hold/C] -fall_to [pin $cap/PRE] -delay_type $delay -max_paths 1]]
    set req [get_property REQUIREMENT $path]
    set slack [get_property SLACK $path]
    set expected [expr {$delay eq "max" ? 20.833333 : 0.0}]
    if {[get_property STARTPOINT_PIN $path] ne "$hold/C" || [get_property ENDPOINT_PIN $path] ne "$cap/PRE" ||
        [get_property STARTPOINT_CLOCK $path] ne "mmcm48" || [get_property ENDPOINT_CLOCK $path] ne "por" ||
        [get_property EXCEPTION $path] ne "" || abs($req-$expected)>0.001 || $slack<0} {
        error "Cold-request $delay recovery/removal mismatch: requirement=$req slack=$slack"
    }
    puts $f "release\t$delay\t$hold/C\t$cap/PRE\tmmcm48\tpor\t$req\t$slack"
}
# Include package-independent propagation through PRE -> Q. A command holds
# assertion for 2 ms. Require even a single complete raw cycle to suffice.
set_max_delay -datapath_only 20.833 -from [pin $hold/C] -to [pin $cap/Q]
set_min_delay 0 -from [pin $hold/C] -to [pin $cap/PRE]
set assertion [unique [get_timing_paths -from [pin $hold/C] -rise_through [pin $cap/PRE] -rise_to [pin $cap/Q] -delay_type max -max_paths 1]]
set release [unique [get_timing_paths -from [pin $hold/C] -fall_to [pin $cap/PRE] -delay_type min -max_paths 1]]
set width [expr {1.040+[get_property DATAPATH_DELAY $assertion]-[get_property DATAPATH_DELAY $release]}]
if {$width<=0 || $width>20.833} {error "Unsafe reloadable reset aperture $width ns"}
puts $f "assert_pulse\tmax\t$hold/C\t$cap/Q\tmmcm48\tpor\t20.833\t[expr {20.833-$width}]"
close $f
puts "PASS qualified reloadable cold-reset assertion and release"
