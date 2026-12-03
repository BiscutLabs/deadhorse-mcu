set result [open logic.tsv w]
set ::seen {}
set S core/soc/digital/subsystem
set targets [list $S/gpio/w/peerUp_s/metastable_reg $S/fromMain_s/metastable_reg $S/haltLite_q/metastable_reg $S/oscillator_coreIdle_s/metastable_reg core/soc/clocks/executor/gate/valid/metastable_reg $S/debugger_ndmAck_q/metastable_reg $S/liteResetSeen_q/metastable_reg]
foreach first $targets {
    set second [string map {metastable_reg stable_reg} $first]
    foreach c [list $first $second] {
        node [get_pins $c/Q]
        foreach leg {D CE CLR} {wire $c $leg}
    }
    emit FAN $first/Q {*}[all_fanout -flat -endpoints_only -from [get_pins $first/Q]]
    foreach k {D CLR} {emit STARTS $first/$k {*}[all_fanin -flat -startpoints_only -to [get_pins $first/$k]]}
}
wire core/soc/clocks/executor/dividedClear_s/stable_reg CLR
source [file join $source_dir owners.tcl]
close $result
set div [audit_clocks]
source [file join $source_dir .. sram_logic.tcl]
set por_clear [get_pins core/soc/por/released_reg/CLR]
set selector [get_pins core/soc/digital/subsystem/powerReset/control/active_reg/Q]
set input_up [get_pins board_up_reg/Q]
set input_brown [get_pins {button[1].stable_reg/Q}]
foreach input [list $por_clear $selector $input_up $input_brown] {exact $input "POR cone pin"}
array unset relevant
foreach cell [all_fanin -flat -only_cells -to $por_clear] {set relevant($cell) 1}
# Independent X at every selector branch must resolve through every reconvergence.
# Actual supply changes from the board sequencer/button remain active timing paths.
foreach {up brown expected} {0 0 1 0 1 1 1 0 0 1 1 1} {
    foreach value {0 1 x} {
        array unset memo
        array unset forced
        set forced($input_up) $up
        set forced($input_brown) $brown
        set forced($selector) $value
        if {[cv [driver $por_clear]] ne $expected} {error "Threshold can influence routed POR clear"}
    }
}
set_false_path -through $selector -through $por_clear
source [file join $source_dir quarantine.tcl]
set out [open directional.tsv w]
puts $out "arcs\tphase\tendpoint\tsource_clock\ttransition\tdelay\tslack\trequirement\tflight\tstartpoint\tto_clock\texception"
foreach arcs {false true} {
config_timing_analysis -enable_preset_clear_arcs $arcs
for {set phase 0} {$phase<6} {incr phase} {
    phase_clocks $div $phase
    foreach first $targets {
        set second [string map {metastable_reg stable_reg} $first]
        foreach pin [list $first/D $second/D] {
            set endpoint [get_pins $pin]
            set clocks {}
            foreach p [all_fanin -flat -startpoints_only -to $endpoint] {
                if {[get_property CLASS $p] ne "pin"} {error "external launch $p to $pin"}
                foreach clk [get_clocks -of_objects $p] {dict set clocks $clk 1}
            }
            foreach clock [dict keys $clocks] {
                foreach edge {rise fall} {foreach type {min max} {
                    set paths [get_timing_paths -quiet -from [get_clocks $clock] -${edge}_to $endpoint -delay_type $type -max_paths 1]
                    if {![llength $paths]} {continue}
                    set path [lindex $paths 0];set sl [get_property SLACK $path]
                    puts $out [join [list $arcs $phase $endpoint $clock $edge $type $sl [get_property REQUIREMENT $path] [get_property DATAPATH_DELAY $path] [get_property STARTPOINT_PIN $path] [get_property ENDPOINT_CLOCK $path] [get_property EXCEPTION $path]] "\t"]
                    if {$sl<0} {report_timing -of_objects $path -append -file [format "bad-%s-%s.rpt" $arcs $phase]}
                }}
            }
        }
    }
    flush $out
}}
close $out
