set result [open warm-logic.tsv w]
set ::seen {}
set ff core/soc/resetDomains/aon/first_reg
set sff core/soc/resetDomains/aon/second_reg
set end [get_pins $ff/CLR]
foreach f [list $ff $sff] {
    node [get_pins $f/Q]
    foreach k {D CE CLR} {wire $f $k}
}
set next [all_fanout -flat -endpoints_only -from [get_pins $ff/Q]]
emit FAN $ff/Q {*}$next
foreach e $next {
    set q [get_cells -of_objects $e]
    if {[get_pins -quiet $q/Q] ne ""} {
        node [get_pins $q/Q]
        foreach k {D CE CLR R} {if {[get_pins -quiet $q/$k] ne ""} {wire $q $k}}
    }
}
set srcs [all_fanin -flat -startpoints_only -to $end]
emit RAWS $end {*}$srcs
close $result
set div [audit_clocks]
config_timing_analysis -enable_preset_clear_arcs false
set out [open directional.tsv w]
puts $out "phase	endpoint	source	transition	delay	slack	requirement	flight	clock	to_clock	exception"
for {set phase 0} {$phase<6} {incr phase} {
    phase_clocks $div $phase
    foreach first [list $ff $sff] {
        set endpoint [get_pins $first/CLR]
        foreach p $srcs {
            if {[get_property CLASS $p] ne "pin"} {error "Unknown raw reset source $p"}
            set cell [exact [get_cells -of_objects $p] source]
            set sq [get_pins $cell/Q]
            if {[llength $sq]!=1} {error "Unknown launch $p"}
            foreach edge {rise fall} {
                foreach type {min max} {
                    set path [get_timing_paths -quiet -from $p -${edge}_through $sq -fall_to $endpoint -delay_type $type -max_paths 1]
                    if {![llength $path]} {continue}
                    set sl [get_property SLACK $path]
                    puts $out [join [list $phase $endpoint $p $edge $type $sl [get_property REQUIREMENT $path] [get_property DATAPATH_DELAY $path] [get_property STARTPOINT_CLOCK $path] [get_property ENDPOINT_CLOCK $path] [get_property EXCEPTION $path]] "	"]
                    if {$sl < 0 && $first eq $ff} {report_timing -of_objects $path -file fail-$phase-[string map {/ _} $cell]-$edge-$type.rpt}
                }
            }
        }
    }
    flush $out
}
close $out

set local [open local.tsv w]
set targets {}
foreach pin $next {lappend targets $pin}
lappend targets [get_pins $ff/D]
foreach e $targets {
    set starts [all_fanin -flat -startpoints_only -to $e]
    foreach s $starts {
        set sc [get_clocks -of_objects $s]
        if {"aon" ni $sc} {error "unexpected foreign launch to synchronous history target $e: $s ($sc)"}
        foreach d {min max} {
            set path [get_timing_paths -quiet -from $s -to $e -delay_type $d -max_paths 1]
            if {[llength $path]!=1} {error "Missing local path $s -> $e ($d)"}
            puts $local [join [list $s $e $d [get_property SLACK $path] [get_property EXCEPTION $path]] "\t"]
        }
    }
}
close $local
