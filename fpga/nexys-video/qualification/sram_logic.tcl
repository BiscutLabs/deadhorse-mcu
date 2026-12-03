proc driver {pin} {
 set os [get_pins -leaf -quiet -of_objects [get_nets -segments -quiet -of_objects $pin] -filter {DIRECTION == OUT}]
 if {[llength $os]!=1} {return ""}
 return [get_property NAME $os]
}
proc cv {name} {
 global forced memo relevant
 if {$name eq ""} {return x}
 if {[info exists forced($name)]} {return $forced($name)}
 if {[info exists memo($name)]} {return $memo($name)}
 set c [file dirname $name]
 set p [file tail $name]
 set ref [get_property REF_NAME [get_cells $c]]
 if {$ref eq "VCC"} {return 1}; if {$ref eq "GND"} {return 0}
 set memo($name) x
 if {![info exists relevant($c)]} {return x}
 if {[regexp {^LUT([0-6])} $ref -> n]} {
  if {$p eq "O5"} {set n 5}
  set init [get_property INIT [get_cells $c]]
  if {![regexp {'h([[:xdigit:]]+)} $init -> hex]} {error "Bad init $init"}
  set lut [expr 0x$hex]
  set rows 0
  for {set i 0} {$i<$n} {incr i} {
   set input [cv [driver [get_pins $c/I$i]]]
   if {$input eq "0"} {continue}
   set ones {}
   foreach r $rows {lappend ones [expr {$r|(1<<$i)}]}
   if {$input eq "x"} {set rows [concat $rows $ones]} else {set rows $ones}
  }
  set states {}
  foreach r $rows {dict set states [expr {($lut>>$r)&1}] 1}
  if {[dict size $states]==1} {set memo($name) [lindex [dict keys $states] 0]}
 } elseif {$ref eq "CARRY4" && [regexp {^(CO|O)\[([0-3])\]$} $p -> output bit]} {
  set ci [cv [driver [get_pins $c/CI]]]
  set cyinit [cv [driver [get_pins $c/CYINIT]]]
  if {$ci eq "1" || $cyinit eq "1"} {set carry 1} elseif {$ci eq "0" && $cyinit eq "0"} {set carry 0} else {set carry x}
  for {set i 0} {$i<=$bit} {incr i} {
   set s [cv [driver [get_pins [format {%s/S[%d]} $c $i]]]]
   set d [cv [driver [get_pins [format {%s/DI[%d]} $c $i]]]]
   if {$i==$bit && $output eq "O"} {
    if {$s ne "x" && $carry ne "x"} {set memo($name) [expr {$s^$carry}]}
    break
   }
   if {$s eq "0"} {set carry $d} elseif {$s eq "x" && $carry ne $d} {set carry x}
   if {$i==$bit} {set memo($name) $carry}
  }
 } elseif {$ref in {INV BUF}} {
  set val [cv [driver [get_pins $c/I]]]
  if {$val ne "x"} {set memo($name) [expr {$ref eq "INV" ? 1-$val : $val}]}
 } elseif {[string match MUXF* $ref]} {
  set s [cv [driver [get_pins $c/S]]]
  set l [cv [driver [get_pins $c/I0]]]
  set h [cv [driver [get_pins $c/I1]]]
  if {$s eq "0" || $l eq $h} {set memo($name) $l} elseif {$s eq "1"} {set memo($name) $h}
 }
 return $memo($name)
}
