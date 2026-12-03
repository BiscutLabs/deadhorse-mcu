# On the routed image, preserve the sampling aperture of the wake-demand OR
# and lite-hart availability decoder. Either decoder can receive simultaneous
# changes from different flops. The named launch-to-sampler routes are short
# enough to violate hold when the main and always-on edges coincide.
set sys core/soc/digital/subsystem
set taps [get_pins [list $sys/fromMain_s/metastable_reg/D $sys/liteResetSeen_q/metastable_reg/D]]
set launches [get_pins [list $sys/toAon/producer/demand_reg/C $sys/resetting_reg/C]]
if {[llength $taps]!=2 || [llength $launches]!=2} {error "Missing control hold endpoints"}

# Isolate these physical paths during hold optimization. Placement targets
# (ns) include margin for the real clock insertion difference. Device-level
# acceptance uses all production and restart clocks after restoration below.
reset_timing
set clock_number 0
foreach pin [concat $launches [get_pins -of_objects [get_cells -of_objects $taps] -filter {REF_PIN_NAME == C}]] {
    create_clock -name route_hold_[incr clock_number] -period 125 $pin
}
set_min_delay 2.0 -from $launches -to $taps
set_max_delay 12.0 -from $launches -to $taps
foreach tap $taps {
    set path [get_timing_paths -from $launches -to $tap -delay_type min -max_paths 1]
    if {[llength $path]!=1 || ![string is double -strict [get_property SLACK $path]]} {
        error "No physical hold path at $tap"
    }
}
phys_opt_design -aggressive_hold_fix
route_design -preserve
reset_timing
read_xdc [file join $board board.xdc]
source [file join $board timing.xdc]
