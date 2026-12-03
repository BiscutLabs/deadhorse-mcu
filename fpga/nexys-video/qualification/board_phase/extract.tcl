# Export the small routed board counter cones, including physical primitive controls.
set checkpoint [file normalize [lindex $argv 0]]
open_checkpoint $checkpoint
set out [open board.tsv w]
proc record {args} {puts $::out [join $args "\t"]}
proc one {xs what} {
    if {[llength $xs] != 1} {error "Expected one $what, found $xs"}
    return [lindex $xs 0]
}
proc driver {pin} {
    set wires [get_nets -quiet -segments -of_objects $pin]
    return [one [get_pins -leaf -quiet -of_objects $wires -filter {DIRECTION == OUT}] "driver for $pin"]
}
set seen {}
proc extract {pin} {
    set name [get_property NAME $pin]
    if {[dict exists $::seen $name]} {return}
    dict set ::seen $name 1
    set c [one [get_cells -of_objects $pin] parent]
    set kind [get_property REF_NAME $c]
    set port [get_property REF_PIN_NAME $pin]
    if {$kind in {VCC GND} || [string match FD* $kind] || ($kind eq "MMCME2_ADV" && $port eq "LOCKED")} {
        record LEAF $name $kind
        return
    }
    set inputs {}
    if {[regexp {^LUT[1-6](_2)?$} $kind]} {
        set params [get_property INIT $c]
        set ports [lsort [get_pins -of_objects $c -filter {DIRECTION == IN}]]
        if {$port eq "O5"} {set ports [lrange $ports 0 4]}
    } elseif {$kind eq "CARRY4"} {
        set params $port
        set ports {}
        foreach input {CI CYINIT {DI[0]} {DI[1]} {DI[2]} {DI[3]} {S[0]} {S[1]} {S[2]} {S[3]}} {
            lappend ports [one [get_pins [list $c/$input]] carry-input]
        }
    } else {error "Unsupported board primitive $kind at $name"}
    foreach p $ports {
        set d [driver $p]
        lappend inputs $d
        extract $d
    }
    record LOGIC $name $kind $params {*}$inputs
}
foreach {base width} {lf_count 10 por_count 5 startup 21} {
    for {set i 0} {$i < $width} {incr i} {lappend cells [format {%s_reg[%d]} $base $i]}
}
lappend cells lf_level_reg por_level_reg board_up_reg lock_meta_reg clock_ready_reg
foreach name $cells {
    set c [one [get_cells [list $name]] board-register]
    set kind [get_property REF_NAME $c]
    if {$kind ni {FDRE FDCE}} {error "Unsupported board register $name: $kind"}
    set clock [driver [get_pins [list $c/C]]]
    if {$clock ne "raw_buf/O"} {error "Unexpected physical board register clock $clock at $name"}
    foreach prop [list_property $c] {
        if {[string match IS_*_INVERTED $prop] && [get_property $prop $c] ni {{} 0 FALSE 1'b0}} {
            error "Unexpected board flip-flop inversion: $name $prop [get_property $prop $c]"
        }
    }
    record FF $name $kind [get_property INIT $c]
    foreach leg [list D CE [expr {$kind eq "FDCE" ? "CLR" : "R"}]] {
        set pin [one [get_pins [list $c/$leg]] register-pin]
        set d [driver $pin]
        record WIRE $name/$leg $d
        extract $d
    }
}
foreach {buffer source} {raw_buf mmcm/CLKOUT0 lf_buf lf_level_reg/Q por_buf por_level_reg/Q} {
    set cell [one [get_cells $buffer] clock-buffer]
    if {[get_property REF_NAME $cell] ne "BUFG" || [driver [get_pins $buffer/I]] ne $source} {
        error "Unexpected root or primitive at global clock buffer $buffer"
    }
}
foreach stage {lock_meta_reg clock_ready_reg} {
    if {[get_property ASYNC_REG [get_cells $stage]] ne "1"} {error "Unqualified clock release stage $stage"}
}
set first_loads [all_fanout -flat -endpoints_only -from [get_pins lock_meta_reg/Q]]
if {[llength $first_loads] != 1 || $first_loads ne "clock_ready_reg/D"} {error "Additional lock metastability load $first_loads"}
# A common release must reach every counter before its next raw edge and
# observe hold/removal on the current edge, including the asynchronous clears.
set timed 0
foreach endpoint [all_fanout -flat -endpoints_only -from [get_pins clock_ready_reg/Q]] {
    set cell [get_cells -quiet -of_objects $endpoint]
    if {[lsearch -exact $cells $cell] < 0} {continue}
    foreach dir {min max} {
        set path [one [get_timing_paths -quiet -from [get_pins clock_ready_reg/C] -through [get_pins clock_ready_reg/Q] -to $endpoint -delay_type $dir -max_paths 1] "release timing at $endpoint"]
        set slack [get_property SLACK $path]
        if {$slack < 0 || [get_property EXCEPTION $path] ne ""} {error "Unqualified local release timing at $endpoint: $dir $slack"}
        incr timed
    }
}
if {$timed < 2} {error "Missing physically timed raw-clock release"}
puts "PASS $timed minimum/maximum local ready paths"
record CLOCK mmcm48 [get_property PERIOD [one [get_clocks mmcm48] raw-clock]]
close $out
