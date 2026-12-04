# Physically scope the modeled radio crossing into the existing AON wake monitor.
# The immutable checkpoint first supplies pin identity, Boolean topology and endpoint isolation.
if {$argc != 1} {error "Expected the routed streaming image"}
open_checkpoint [file normalize [lindex $argv 0]]
if {![report_route_status -boolean_check ROUTED_FULLY]} {error "Incomplete route"}
proc single {xs} {if {[llength $xs]!=1} {error "Expected exactly one physical object: $xs"};return [lindex $xs 0]}
proc pin {name} {return [single [get_pins -quiet $name]]}
proc drivers {input} {
    return [get_pins -leaf -of_objects [get_nets -segments -of_objects $input] -filter {DIRECTION == OUT}]
}
set wake core/soc/digital/subsystem/uartWake_monitor_1/synchronizer
set meta [single [get_cells $wake/metastable_reg]]
set stable [single [get_cells $wake/stable_reg]]
set radio [single [get_cells {gazebo_hil/radioTx/shift_reg[0]}]]
foreach c [list $meta $stable] {
    if {![get_property ASYNC_REG $c] || [get_property REF_NAME $c] ne "FDCE"} {
        error "Unexpected sampler $c ([get_property ASYNC_REG $c], [get_property REF_NAME $c])"
    }
}
if {[get_property REF_NAME $radio] ne "FDRE"} {error "Radio wire must have a registered launcher"}
foreach n [list {core/input_in[7]} gazebo_hil/crsfSense gazebo_hil/crsfTx] {
    if {[single [drivers [pin $n]]] ne "$radio/Q"} {error "Unexpected UART1 wire driver at $n"}
}
if {[single [all_fanout -flat -endpoints_only -from [pin $meta/Q]]] ne "$stable/D" ||
    [single [drivers [pin $stable/D]]] ne "$meta/Q"} {error "Sampler first stage has a bypass or additional users"}
set lut [single [get_cells -of_objects [single [drivers [pin $meta/D]]]]]
if {[single [all_fanout -flat -endpoints_only -from [pin $lut/O]]] ne "$meta/D"} {
    error "UART1 wake XNOR bypasses the physical first sampling stage"
}
puts "Observed receiving LUT $lut [get_property REF_NAME $lut] [get_property INIT $lut]"
set f [open topology.tsv w]
puts $f "pin\tdriver\tcell"
set inputs [get_pins -of_objects $lut -filter {DIRECTION == IN && REF_PIN_NAME =~ I*}]
foreach i $inputs {
    set src [single [drivers $i]]
    set driverCell [single [get_cells -of_objects $src]]
    puts $f "$i\t$src\t[get_property REF_NAME $driverCell]"
}
close $f
if {[get_property REF_NAME $lut] ne "LUT2" || [llength $inputs]!=2 ||
    [get_property INIT $lut] ne "4'h9"} {error "Unexpected UART wake polarity cone"}
set found 0
set invert {}
foreach i $inputs {
    set src [single [drivers $i]]
    if {$src eq "$radio/Q"} {incr found} else {set invert [single [get_cells -of_objects $src]]}
}
if {$found!=1 || $invert ne {core/soc/digital/subsystem/oscillator/uartPolarity_REG_reg[1]} ||
    [get_property REF_NAME $invert] ni {FDCE FDRE}} {error "Unexpected UART polarity control: $invert"}

# The full physical gate separately proves that the LF root toggles every 732 enabled
# raw edges, with startup on the fixed board-up threshold. This /24 phase grid
# includes all /1464 AON capture edges and every intervening raw launch.
reset_timing
create_clock -name board100 -period 10 [get_ports sysclk]
create_generated_clock -name aon -source [pin lf_level_reg/C] -edges {23 47 71} [pin lf_buf/O]
set f [open timing.tsv w]
puts $f "purpose\tdelay\tlaunch\tendpoint\tfrom\tto\trequirement_ns\tslack_ns"
set issues {}
foreach spec [list [list serial $radio $meta mmcm48] [list polarity $invert $meta aon] [list sampler $meta $stable aon]] {
    lassign $spec role launch dest sourceClock
    foreach delay {min max} {
        set p [single [get_timing_paths -from [pin $launch/C] -to [pin $dest/D] -delay_type $delay -max_paths 1]]
        set sc [get_property STARTPOINT_CLOCK $p]
        set dc [get_property ENDPOINT_CLOCK $p]
        set req [get_property REQUIREMENT $p]
        set slack [get_property SLACK $p]
        report_timing -of_objects $p -input_pins -path_type full_clock_expanded -file $role-$delay.rpt
        puts $f [join [list $role $delay $launch/C $dest/D $sc $dc $req $slack] "\t"]
        flush $f
        if {$sc ne $sourceClock || $dc ne "aon" || [get_property EXCEPTION $p] ne "" ||
            ![string is double -strict $slack] || $slack<0} {lappend issues "$role $delay timing: $sc/$dc $req $slack"}
        if {$role eq "serial" && ($delay eq "max" ? abs($req-20.833333)>0.001 : abs($req)>0.001)} {
            lappend issues "Unexpected fastest raw/AON edge spacing ($req)"
        }
    }
}
close $f
if {[llength $issues]} {error "UART wake timing failed: $issues"}
puts "PASS routed serial and polarity timing, two-stage AON wake sampling and isolated UART1 injection"
