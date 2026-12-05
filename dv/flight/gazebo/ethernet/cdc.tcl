# Each Gray FIFO pointer has eight bits, crossing to its own first-stage FFs.
# Constrain propagation and skew to less than one 125 MHz edge interval.
set first [get_cells -hier -filter {NAME =~ gazebo_ethernet/* && MR_FF == TRUE}]
if {![llength $first]} {error "missing LiteEth first-stage registers"}
set groups [dict create]
foreach ff $first {
    if {![get_property ASYNC_REG $ff]} {error "unmarked first stage $ff"}
    set d [one [get_pins $ff/D]]
    set driver [one [get_pins -leaf -of_objects [get_nets -segments -of_objects $d] -filter {DIRECTION == OUT}]]
    set src [one [get_cells -of_objects $driver]]
    if {[regexp {^(.*graycounter[01]_q_reg)\[[0-7]\]$} $src -> group]} {
        dict lappend groups $group $ff
    } else {
        # The remaining MultiReg inputs are single-bit flags/toggles and resets.
        if {![regexp {multiregimpl[0-9]+_reg$} $ff]} {error "unexpected synchronizer source $driver to $d"}
        set_false_path -to $d
    }
}
if {[dict size $groups]!=4} {error "expected four Gray pointers, got [dict keys $groups]"}
dict for {group ffs} $groups {
    if {[llength $ffs]!=8} {error "incomplete pointer $group"}
    set dest [get_pins -of_objects $ffs -filter {REF_PIN_NAME == D}]
    set launch [get_pins -leaf -of_objects [get_nets -segments -of_objects $dest] -filter {DIRECTION == OUT}]
    set launchClock [get_pins -of_objects [get_cells -of_objects $launch] -filter {REF_PIN_NAME == C}]
    if {[llength $launchClock] != 8} {error "missing Gray pointer launch clocks in $group"}
    set_max_delay -datapath_only 7.5 -from $launchClock -to $dest
    set_bus_skew 4.0 -from $launchClock -to $dest
}
# LiteX reset synchronizers asynchronously assert through PRE, then release
# through the marked pair of flops in the destination clock domain.
foreach attr {ARS_FF1 ARS_FF2} {
    set stages [get_cells -hier -filter "NAME =~ gazebo_ethernet/* && $attr == TRUE"]
    if {![llength $stages]} {error "missing LiteEth $attr reset stage"}
    set_false_path -to [get_pins -of_objects $stages -filter {REF_PIN_NAME == PRE}]
}
