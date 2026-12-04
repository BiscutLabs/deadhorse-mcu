# Each routed RAMB36E1 holds one 4096 x 8 lane in the 4096 x 9 TDP
# configuration. Check every used data, address, write and enable input.
set blocks [get_cells -hier -filter "NAME =~ $ram/* && REF_NAME =~ RAMB*"]
set other [get_cells -quiet -hier -filter "NAME =~ $ram/* && (REF_NAME =~ RAMD* || REF_NAME =~ RAMS* || REF_NAME =~ LD*)"]
if {[llength $blocks] != 4 || [llength $other]} {error "Unexpected runtime storage: $blocks $other"}
proc runtime_driver {p} {
    set nets [get_nets -quiet -segments -of_objects [one [get_pins $p]]]
    return [one [get_pins -quiet -leaf -of_objects $nets -filter {DIRECTION == OUT}]]
}
proc runtime_const {pin ref} {
    if {[get_property REF_NAME [get_cells -of_objects [runtime_driver $pin]]] ne $ref} {
        error "Expected $ref driving $pin"
    }
}
set endpoints 0
foreach b $blocks {
    if {[get_property REF_NAME $b] ne "RAMB36E1" || [get_property RAM_MODE $b] ne "TDP" ||
        [get_property WRITE_WIDTH_A $b] != 9 || [get_property READ_WIDTH_A $b] != 9 ||
        [get_property WRITE_WIDTH_B $b] != 0 || [get_property READ_WIDTH_B $b] != 0} {
        error "Unexpected runtime RAM geometry: $b"
    }
    if {[get_property NAME [one [get_clocks -of_objects [get_pins $b/CLKARDCLK]]]] ne "main8"} {
        error "Unexpected runtime RAM clock at $b"
    }
    runtime_const $b/ENARDEN VCC
    runtime_const $b/ENBWREN GND
    foreach i {0 1 2 15} {runtime_const [format {%s/ADDRARDADDR[%d]} $b $i] VCC}
    foreach i {1 2 3} {runtime_const [format {%s/WEA[%d]} $b $i] GND}
    runtime_const [format {%s/DIPADIP[0]} $b] VCC
    set active [list [format {%s/WEA[0]} $b]]
    for {set i 3} {$i <= 14} {incr i} {lappend active [format {%s/ADDRARDADDR[%d]} $b $i]}
    for {set i 0} {$i < 8} {incr i} {lappend active [format {%s/DIADI[%d]} $b $i]}
    foreach endpoint $active {
        set pin [one [get_pins $endpoint]]
        runtime_driver $pin
        set starts [all_fanin -flat -startpoints_only -to $pin]
        if {![llength $starts]} {error "Missing runtime RAM sources for $pin"}
        foreach start $starts {
            set owner [one [get_cells -quiet -of_objects $start]]
            if {[get_property REF_NAME $owner] ni {FDRE FDSE} ||
                [get_property NAME [one [get_clocks -of_objects [get_pins $owner/C]]]] ne "main8"} {
                error "Unexpected runtime RAM source $start for $pin"
            }
        }
        foreach delay {max min} {
            set paths [get_timing_paths -quiet -delay_type $delay -to $pin -max_paths 1]
            if {![llength $paths] || [get_property SLACK $paths] < 0} {error "Missing or failing $delay timing at $pin"}
        }
        incr endpoints
    }
}
if {$endpoints != 84} {error "Incomplete runtime RAM endpoint inventory"}
puts "FW14 ROUTED: 131072 data bits, $endpoints active synchronous endpoints with setup and hold"
