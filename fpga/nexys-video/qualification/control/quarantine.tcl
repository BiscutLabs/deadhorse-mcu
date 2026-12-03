# Quarantine checks precede all source-specific timing exclusions. Both sampler
# stages use the same AON release, which is asynchronously cleared by debug reset.
set ndm {core/soc/digital/subsystem/debugger/dm/i_dm_csrs/dmcontrol_q_reg[ndmreset]}
set release_first core/soc/resetDomains/released_warmMain_r/first_reg
set root_clear [exact [drivers [get_pins $release_first/CLR]] warm-root-clear-driver]
set v [open quarantine.tsv w]
puts $v "phase\tstage\tendpoint\tdelay\tslack\tflight\tsource_clock\tdestination_clock\texception"
config_timing_analysis -enable_preset_clear_arcs true
for {set phase 0} {$phase<6} {incr phase} {
    phase_clocks $div $phase
    foreach group [list $S/oscillator_coreIdle_s $S/fromMain_s] {
        foreach stage {metastable_reg stable_reg} {
            set c $group/$stage
            set sinks [all_fanout -flat -endpoints_only -from [get_pins $c/Q]]
            if {![llength $sinks]} {error "Missing monitored AON sinks on $c"}
            foreach sink $sinks {
                if {[get_property CLASS $sink] ne "pin" || [get_property REF_PIN_NAME $sink] ni {D CE}} {
                    error "Unsupported AON consumer $sink from $c"
                }
                set sc [get_cells -of_objects $sink]
                if {[get_clocks -of_objects [get_pins $sc/C]] ne "aon"} {error "Unexpected consumer clock at $sink"}
            }
            # Obtain each sink's worst path in a single timing query for each
            # corner. Verify endpoint identities before accepting any margin.
            foreach type {min max} {
                set paths [get_timing_paths -quiet -from [get_pins $ndm/C] \
                    -rise_through [get_pins $ndm/Q] -rise_through $root_clear \
                    -rise_through [get_pins $c/CLR] -fall_through [get_pins $c/Q] \
                    -to $sinks -delay_type $type -max_paths [llength $sinks] -nworst 1]
                set returned {}
                foreach path $paths {
                    set sink [get_property ENDPOINT_PIN $path]
                    lappend returned $sink
                    puts $v [join [list $phase $c $sink $type [get_property SLACK $path] [get_property DATAPATH_DELAY $path] [get_property STARTPOINT_CLOCK $path] [get_property ENDPOINT_CLOCK $path] [get_property EXCEPTION $path]] "\t"]
                }
                if {[lsort $sinks] ne [lsort $returned]} {error "Missing or duplicate $type reset quarantine path through $c: expected $sinks; observed $returned"}
            }
        }
    }
    flush $v
}
close $v
foreach group [list $S/oscillator_coreIdle_s $S/fromMain_s] {
    set first_d [get_pins $group/metastable_reg/D]
    # Only clock-launched falling outputs are impossible. Raw CLR assertion
    # remains timed, as do other source and destination transitions.
    foreach c [list $handoff $root_ff $consumer/release_stage_1_reg $cold_release/second_reg] {
        set_false_path -from [get_pins $c/C] -fall_through [get_pins $c/Q] -to $first_d
    }
    set_false_path -from [get_pins $ndm/C] -rise_through [get_pins $ndm/Q] -rise_through $root_clear -to $first_d
}
