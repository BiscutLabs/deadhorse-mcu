# Read the implemented primitive graph and the actual timing path objects.
proc emit {args} {puts $::result [join $args "\t"]}
proc exact {lst what} {
 if {[llength $lst] != 1} {error "Expected one $what: $lst"}
 return [lindex $lst 0]
}
proc drivers {pin} {
 return [get_pins -quiet -leaf -of_objects [get_nets -segments -of_objects $pin] -filter {DIRECTION == OUT}]
}
proc clk {cell} {return [get_clocks -quiet -of_objects [get_pins $cell/C]]}
proc node {pin} {
 set pin [get_property NAME $pin]
 if {[dict exists $::seen $pin]} {return}
 dict set ::seen $pin 1
 set cell [exact [get_cells -of_objects [get_pins $pin]] parent]
 set ref [get_property REF_NAME $cell]
 if {[string match FD* $ref]} {
   emit REG $pin $ref [clk $cell] [get_property ASYNC_REG $cell] [get_property IS_C_INVERTED $cell]
 } elseif {$ref in {GND VCC}} {emit CONST $pin $ref
 } elseif {[regexp {^LUT[1-6](_2)?$} $ref]} {
   set ins {}
   foreach ip [lsort [get_pins -of_objects $cell -filter {DIRECTION == IN}]] {
     set driver [exact [drivers $ip] driver]
     lappend ins $driver
     node $driver
   }
   emit LUT $pin $ref [get_property INIT $cell] {*}$ins
 } else {emit UNSUPPORTED $pin $ref}
}
proc wire {cell leg} {
 set pin [get_pins $cell/$leg]
 set driver [exact [drivers $pin] driver]
 emit WIRE $cell/$leg $driver
 node $driver
}
proc local_timing {cell} {
 foreach p [all_fanin -flat -startpoints_only -to [get_pins $cell/D]] {
   if {[get_property CLASS $p] ne "pin"} {continue}
   set driver [exact [get_cells -of_objects $p] "startpoint cell"]
   if {[clk $driver] eq [clk $cell]} {
     foreach d {min max} {time_leg $p $cell/D $d}
   }
 }
}
proc time_leg {from to dir} {
 set path [get_timing_paths -quiet -from [get_pins $from] -to [get_pins $to] -delay_type $dir -max_paths 1]
 if {[llength $path]!=1} {emit UNTIMED $from $to $dir;return}
 emit TIME $from $to $dir [get_property REQUIREMENT $path] [get_property SLACK $path] [get_property DATAPATH_DELAY $path] [get_property EXCEPTION $path]
}

proc phase_clocks {divider phase} {
    set e [expr {2*$phase+1}]
    create_generated_clock -name main8 -source [get_pins $divider/level_reg/C] -edges [list $e [expr {$e+6}] [expr {$e+12}]] [get_pins $divider/buffer/O]
    # /24 contains every actual AON edge, since 1464 = 61 * 24.
    create_generated_clock -name aon -source [get_pins lf_level_reg/C] -edges {23 47 71} [get_pins lf_buf/O]
    create_generated_clock -name por -source [get_pins por_level_reg/C] -edges {47 95 143} [get_pins por_buf/O]
}
proc audit_clocks {} {
    reset_timing
    create_clock -name board100 -period 10 [get_ports sysclk]
    create_clock -name tck -period 1000 [get_ports {inputs[3]}]
    return [exact [get_cells -hier -filter {REF_NAME == OscDivider}] divider]
}
