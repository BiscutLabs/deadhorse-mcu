# Characterize physical comparison logic for the three board supply levels.
set_param general.maxThreads 4
open_checkpoint [lindex $argv 0]
source [file join [file dirname [file normalize [info script]]] sram_logic.tcl]
proc apply_values {args} {
    global forced memo relevant
    array unset forced; array unset memo; array unset relevant
    foreach {name value} $args {
        set out [driver $name]
        if {$out eq ""} {error "No physical driver for $name"}
        set forced($out) $value
        foreach c [all_fanout -flat -only_cells -from [get_pins $out]] {set relevant($c) 1}
    }
}
set up [get_pins board_up_reg/Q]
set brown [get_pins {button[1].stable_reg/Q}]
set threshold [get_pins -hier -filter {NAME =~ */powerReset/control/active_reg/Q}]
set por [get_cells -hier -filter {REF_NAME == PorBrownoutModel}]
set clear [get_pins $por/released_reg/CLR]
set power_clear [get_pins $por/powered_reg/CLR]
set brown_clear [get_pins $por/brown_reg/CLR]
set history [get_pins [format {%s/previous_reg[0]/CLR} $por]]
if {[driver $history] ne [driver $clear]} {error "POR history does not share the qualified supply clear"}
foreach item [list $up $brown $threshold $por $clear $power_clear $brown_clear] {
    if {[llength $item]!=1} {error "Unresolved physical endpoint: $item"}
}
foreach {valid pressed supply_rst power_rst} {0 0 1 1 0 1 1 1 1 0 0 0 1 1 1 0} {
    foreach t {0 1 x} {
        set args1 [list $up $valid $brown $pressed]
        if {$t ne "x"} {lappend args1 $threshold $t}
        apply_values {*}$args1
        foreach {pin expected} [list $clear $supply_rst $power_clear $power_rst $brown_clear $power_rst] {
            set level [cv [driver $pin]]
            puts "OBSERVER valid=$valid pressed=$pressed threshold=$t $pin=$level wanted=$expected"
            if {$level ne "$expected"} {error "Unresolved board supply comparator $pin, threshold=$t, valid=$valid, pressed=$pressed"}
        }
    }
}
puts "PASS routed POR thresholds and asynchronous clear outputs"

# A powered board_up rises once, on raw edge 1,440,000. Check a superset
# that permits this transition at every falling POR edge. The board fixture
# also checks both divider phases and the startup transition at every raw edge.
reset_timing
config_timing_analysis -enable_preset_clear_arcs true
create_clock -name board100 -period 10 [get_ports sysclk]
create_generated_clock -name por -source [get_pins por_level_reg/C] -edges {47 95 143} [get_pins por_buf/O]
create_generated_clock -name aon -source [get_pins lf_level_reg/C] -edges {23 47 71} [get_pins lf_buf/O]
create_generated_clock -name startup -source [get_pins raw_buf/O] -edges {95 143 191} [get_pins board_up_reg/C]
set counts [get_pins -hier -filter {NAME =~ */por/count_reg*/CE}]
if {[llength $counts] != 10} {error "Unexpected POR counter CE inventory"}
set release_d [get_pins $por/released_reg/D]
set previous_d [get_pins [format {%s/previous_reg[0]/D} $por]]
foreach {launch destinations period} [list startup [concat $counts $clear $power_clear $brown_clear $history $release_d] 500.0 aon [concat $counts $release_d $previous_d] 250.0] {
    foreach endpoint $destinations {
        foreach delay {min max} {
            set paths [get_timing_paths -quiet -from [get_clocks $launch] -to $endpoint -delay_type $delay -max_paths 1]
            if {[llength $paths] != 1} {error "Missing $launch -> $endpoint $delay check"}
            set slack [get_property SLACK $paths]
            set req [get_property REQUIREMENT $paths]
            puts "POR_TIMING $launch $endpoint $delay req=$req slack=$slack"
            if {$slack < 0 || abs(abs($req)-$period)>0.005} {error "Failed $launch -> $endpoint $delay: requirement=$req, slack=$slack"}
        }
    }
}
puts "PASS routed POR timing for startup and live threshold selection"
