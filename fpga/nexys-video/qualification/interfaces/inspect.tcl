set part [lindex $argv 0]
open_checkpoint $part
report_cdc -details -file fresh-cdc.rpt
set result [open inventory.tsv w]
set ::seen {}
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
 } elseif {[regexp {^LUT[1-6]$} $ref]} {
   set ins {}
   foreach ip [lsort [get_pins -of_objects $cell -filter {DIRECTION == IN}]] {
     set driver [exact [drivers $ip] driver]
     lappend ins $driver
     node $driver
   }
   emit LUT $pin $ref [get_property INIT $cell] {*}$ins
 } elseif {$ref eq "IBUF"} {emit PAD $pin $ref} else {error "Unsupported driver $ref at $pin"}
}
proc wire {cell leg} {
 set pin [get_pins $cell/$leg]
 set driver [exact [drivers $pin] driver]
 emit WIRE $cell/$leg $driver
 node $driver
}
proc time_leg {from to dir} {
 set path [get_timing_paths -quiet -from [get_pins $from] -to [get_pins $to] -delay_type $dir -max_paths 1]
 if {[llength $path]!=1} {emit UNTIMED $from $to $dir;return}
 emit TIME $from $to $dir [get_property REQUIREMENT $path] [get_property SLACK $path] [get_property DATAPATH_DELAY $path] [get_property EXCEPTION $path]
}
set mod core/soc/digital/subsystem
emit DEVICE [get_property PART [current_design]]
foreach name {aon main8 mmcm48 por tck} {
    emit CLOCK $name [get_property PERIOD [exact [get_clocks $name] clock]]
}
set groups [list $mod/debugWake_q {metastable stable}]
foreach branch {ar br} {lappend groups $mod/debugger/transport/fence/$branch {first second}}
foreach branch {ab ba} {lappend groups $mod/debugger/transport/fence/$branch {metastable stable}}
foreach name {usbAppUp_r usbSlotUp_r usb/appRoot_r usb/usbUp_r usb/aonUp_r} {
 lappend groups $mod/$name {first second}
}
foreach name {toAon leaf} {
 foreach branch {ar br} {lappend groups $mod/$name/transport/$branch {first second}}
 foreach branch {ab ba} {lappend groups $mod/$name/transport/$branch {metastable stable}}
}
foreach name {remoteBusy_s remoteRun_s remoteReset_s} {lappend groups $mod/bist/$name {metastable stable}}
foreach {inst stages} $groups {
    foreach stage $stages {
        set c [exact [get_cells $inst/${stage}_reg] stage]
        emit STAGE $c [get_property REF_NAME $c] [clk $c] [get_property ASYNC_REG $c]
        foreach leg {D CE CLR} {
            wire $c $leg
            foreach p [all_fanin -flat -startpoints_only -to [get_pins $c/$leg]] {
                if {[get_property CLASS $p] ne "pin"} {emit PORT $c/$leg $p; continue}
                set driver [get_cells -of_objects $p]
                if {[get_property IS_SEQUENTIAL $driver] != 1} {continue}
                set same [expr {[clk $driver] eq [clk $c]}]
                foreach type [expr {$same ? [list max min] : [list max]}] {time_leg $p $c/$leg $type}
            }
        }
        set fan [all_fanout -flat -endpoints_only -from [get_pins $c/Q]]
        if {$stage in {first metastable}} {emit FAN $c/Q {*}$fan} else {emit FANCOUNT $c/Q [llength $fan]}
    }
}
foreach {inst stages} $groups {
 if {$stages ne {first second}} {continue}
 foreach stage $stages {
  set pin [get_pins $inst/${stage}_reg/CLR]
  foreach source [all_fanin -flat -startpoints_only -to $pin] {
   if {[get_property CLASS $source] ne "pin"} {error "unnamed release source $source"}
   foreach transition {rise fall} {
    set paths [get_timing_paths -quiet -from $source -${transition}_to $pin -delay_type max -max_paths 1]
    if {![llength $paths]} {error "unmeasured $source $pin $transition"}
    emit RESET_ARC $source $pin $transition [get_property DATAPATH_DELAY $paths] [get_property CORNER $paths]
   }
  }
 }
}
# Capture the three original package GPIO lanes and all receiving stages.
# A bus synchronizer is reviewed lane by lane; no coherent bus value is assumed.
foreach i {0 1 2} event {c c_1 c_2} {
    set base $mod/aonGpio/$event
    foreach scalar [list $base/level $base/sync] {
        foreach stage {metastable stable} {
            set c [exact [get_cells $scalar/${stage}_reg] stage]
            emit STAGE $c [get_property REF_NAME $c] [clk $c] [get_property ASYNC_REG $c]
            foreach leg {D CE CLR} {wire $c $leg}
            if {$stage eq "metastable"} {
                emit FAN $c/Q {*}[all_fanout -flat -endpoints_only -from [get_pins $c/Q]]
                foreach type {min max} {time_leg $c/C $scalar/stable_reg/D $type}
            }
        }
    }
    foreach owner {aonGpio/inputs aonGpio/mainDrive gpio/w/inputSync gpio/sync} {
        set named1 [format {%s/%s/metastable_reg[%d]} $mod $owner $i]
        set named2 [format {%s/%s/stable_reg[%d]} $mod $owner $i]
        foreach c [list $named1 $named2] {
            set cell [exact [get_cells [list $c]] lane]
            emit STAGE $cell [get_property REF_NAME $cell] [clk $cell] [get_property ASYNC_REG $cell]
            foreach leg {D CE CLR} {wire $cell $leg}
        }
        emit FAN $named1/Q {*}[all_fanout -flat -endpoints_only -from [get_pins [list $named1/Q]]]
        foreach type {min max} {time_leg $named1/C $named2/D $type}
    }
    set flag [exact [get_cells $base/captured_reg] flag]
    emit EVENT $flag [get_property REF_NAME $flag] [clk $flag]
    foreach leg {PRE CE D} {wire $flag $leg}
    emit FAN $flag/Q {*}[all_fanout -flat -endpoints_only -from [get_pins $flag/Q]]
    set ack [exact [get_cells $mod/ownerAck_ack_${i}_reg] ack]
    foreach leg {D CE} {wire $ack $leg}
}
foreach c [list $mod/aonSpi/input_0/metastable_reg $mod/aonSpi/input_0/stable_reg] {
    set cell [exact [get_cells $c] spi]
    emit STAGE $cell [get_property REF_NAME $cell] [clk $cell] [get_property ASYNC_REG $cell]
    foreach leg {D CE CLR} {wire $cell $leg}
}
set spi $mod/aonSpi/input_0
emit FAN $spi/metastable_reg/Q {*}[all_fanout -flat -endpoints_only -from [get_pins $spi/metastable_reg/Q]]
foreach type {min max} {time_leg $spi/metastable_reg/C $spi/stable_reg/D $type}
set strap [exact [get_cells $mod/bootStrap/sampled_reg] strap]
emit STRAP $strap [get_property REF_NAME $strap] [clk $strap]
foreach leg {D CE} {wire $strap $leg}
# A report row names a single representative timing path. Preserve that identity
# while checking the full decoded input cone independently in Python.
set cdc [open fresh-cdc.rpt r]
foreach row [split [read $cdc] "\n"] {
    if {![regexp {^\s*\d+\s+CDC-\d+\s+Critical\s+} $row]} {continue}
    set fields [regexp -all -inline {\S+} $row]
    set endpoint [lindex $fields end]
    if {[regexp {/subsystem/(aonGpio|aonSpi|gpio|bootStrap)/} $endpoint]} {
        time_leg [lindex $fields end-1] $endpoint max
    }
}
close $cdc
foreach i {0 1 2} event {c c_1 c_2} {
    set port [exact [get_ports [list [format {pads[%d]} [expr {$i+1}]]]] package-pad]
    set pin [get_pins $mod/aonGpio/$event/captured_reg/PRE]
    foreach edge {rise fall} {
        set path [exact [get_timing_paths -quiet -from $port -${edge}_to $pin -delay_type max -max_paths 1] package-path]
        emit PAD_ARC $port $pin $edge [get_property DATAPATH_DELAY $path] [get_property CORNER $path]
    }
}
close $result
