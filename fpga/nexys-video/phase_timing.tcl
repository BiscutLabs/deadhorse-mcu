# Check exact report endpoints. Substitute faster divided clocks with a
# superset of actual capture edges so Vivado can expand all edge pairs.
set_param general.maxThreads 4
if {[llength $argv]!=2} {error "Supply routed.dcp and the endpoint list produced by crossings.py"}
open_checkpoint [lindex $argv 0]
source [lindex $argv 1]
reset_timing
create_clock -name board100 -period 10 [get_ports sysclk]
create_clock -name tck -period 1000 [get_ports {inputs[3]}]
set div [get_cells -hier -filter {REF_NAME == OscDivider}]
set out [open grid.csv w]
puts $out "assertion_arcs,phase,type,src,dst,slack_ns,from,to"
foreach arcs {false true} {
    config_timing_analysis -enable_preset_clear_arcs $arcs
    for {set phase 0} {$phase < 6} {incr phase} {
        set e [expr {2*$phase+1}]
        create_generated_clock -name main8 -source [get_pins $div/level_reg/C] -edges [list $e [expr {$e+6}] [expr {$e+12}]] [get_pins $div/buffer/O]
        # Same raw rising-edge residues as the first LF/POR rising edge.
        # 1464 = 61*24, so a /24 clock includes every LF rising edge.
        # Its falling edges include the LF falling edges as well (61 is odd).
        create_generated_clock -name aon -source [get_pins lf_level_reg/C] -edges {23 47 71} [get_pins lf_buf/O]
        create_generated_clock -name por -source [get_pins por_level_reg/C] -edges {47 95 143} [get_pins por_buf/O]
        foreach pair [array names ends] {
            lassign [split $pair ,] src dst
            set pins [get_pins $ends($pair)]
            if {[llength $pins]!=[llength $ends($pair)]} {error "Missing $pair endpoints"}
            foreach type {min max} {
                set paths [get_timing_paths -quiet -from [get_clocks $src] -to $pins -delay_type $type -max_paths [llength $pins] -nworst 1]
                set covered [dict create]
                foreach p $paths {
                    set ep [get_property ENDPOINT_PIN $p]
                    dict set covered $ep 1
                    puts $out "$arcs,$phase,$type,$src,$dst,[get_property SLACK $p],[get_property STARTPOINT_PIN $p],$ep"
                }
                foreach ep $pins {
                    if {![dict exists $covered $ep]} {puts $out "$arcs,$phase,$type,$src,$dst,no_path,,$ep"}
                }
            }
        }
        flush $out
    }
}
close $out
