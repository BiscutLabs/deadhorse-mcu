# Applied to the synthesized hierarchy. Fail closed on renamed clock roots.
proc unique_pin {cells pin} {
    if {[llength $cells] != 1} {error "Expected one cell for $pin; found $cells"}
    return [get_pins [lindex $cells 0]/$pin]
}
set divider [get_cells -hier -filter {REF_NAME == OscDivider}]
if {[llength $divider] != 1} {error "Expected one production divider: $divider"}
set level [get_cells $divider/level_reg]
create_generated_clock -name main8 -source [unique_pin $level C] -divide_by 6 [unique_pin [get_cells $divider/buffer] O]
foreach {clock register buffer divisor} {aon lf_level_reg lf_buf 1464 por por_level_reg por_buf 48} {
    set ff [get_cells $register]
    create_generated_clock -name $clock -source [unique_pin $ff C] -divide_by $divisor [unique_pin [get_cells $buffer] O]
}
# AON/POR phase and external TCK phase are outside the chip contract. Use
# point-to-point exceptions so FIFO data budgets survive exception precedence.
# Keep 48 MHz -> main8 (and reverse) timed. Also time both main clock gates.
# Bound transfer flight time without assuming any phase on the async domains.
# The conservative budget is one fastest source/receiver period. It also
# covers FIFO bundled payload before synchronized write-pointer visibility.
# report_cdc independently checks the topology for every asynchronous pair.
foreach src {mmcm48 main8 aon por tck} {
    foreach dst {mmcm48 main8 aon por tck} {
        if {$src == $dst || ($src in {mmcm48 main8} && $dst in {mmcm48 main8})} {continue}
        set_max_delay -datapath_only 20.833 -from [get_clocks $src] -to [get_clocks $dst]
    }
}
set count_sync 0
set count_gray 0
set_property ASYNC_REG TRUE [get_cells {osc_enable_meta_reg osc_enable_sync_reg}]
set_false_path -to [get_pins osc_enable_meta_reg/D]
foreach sync [get_cells -hier -filter {REF_NAME =~ CdcSync*}] {
    set first [get_cells -quiet $sync/metastable_reg* -filter {REF_NAME =~ FD*}]
    set second [get_cells -quiet $sync/stable_reg* -filter {REF_NAME =~ FD*}]
    if {![llength $first] || ![llength $second]} {continue}
    set_property ASYNC_REG TRUE [concat $first $second]
    incr count_sync
    set dst [get_pins -of_objects $first -filter {REF_PIN_NAME == D}]
    set launch [all_fanin -flat -startpoints_only -to $dst]
    # all_fanin gives the launch clock pin. The top bit of Gray equals the
    # binary pointer MSB and synthesis may merge the two flip-flops.
    set ptr [filter $launch {CLASS == pin && (NAME =~ */gray_reg*/C || NAME =~ */binary_reg*/C)}]
    if {[llength $ptr]} {
        # The tightest possible source period is the 48 MHz clock.
        set_max_delay -datapath_only 20.833 -from $ptr -to $dst
        set_bus_skew 20.833 -from $ptr -to $dst
        incr count_gray
    }
    # Asynchronous external data may stop only at the first receiving stage.
    set primary [filter $launch {CLASS == port}]
    if {[llength $primary]} {set_false_path -from $primary -to $dst}
}
if {!$count_sync || !$count_gray} {error "Missing synchronizers or Gray transfers"}
foreach release [get_cells -hier -filter {REF_NAME =~ ResetRelease*}] {
    set regs [concat [get_cells -quiet $release/first_reg] [get_cells -quiet $release/second_reg]]
    if {[llength $regs] == 2} {set_property ASYNC_REG TRUE $regs}
}
# JTAG is launched on the falling edge and captured on the following rising
# edge. Assumed low-speed breakout/adapter budget, to be checked on the bench.
set_input_delay -clock tck -clock_fall -max 30 [get_ports {inputs[4] inputs[5]}]
set_input_delay -clock tck -clock_fall -min 0 [get_ports {inputs[4] inputs[5]}]
set_output_delay -clock tck -max 30 [get_ports {pads[8]}]
set_output_delay -clock tck -min 0 [get_ports {pads[8]}]
# JTAG commands start after board_up and lock. Only its startup tristate
# control is static during a scan. Keep TDO data and TAP enable timed.
set_false_path -from [unique_pin [get_cells board_up_reg] C] -to [get_ports {pads[8]}]
# Independent of a host's phase, bound board-side flight time to one 48 MHz
# period. Protocol rates, setup at the external device and cable delay are
# interface-specific bench checks. More specific first-stage exceptions above
# remain limited to their exact receiving pins.
set async_inputs {}
set async_outputs {}
foreach port [get_ports] {
    set n [get_property NAME $port]
    set dir [get_property DIRECTION $port]
    if {$dir in {IN INOUT} && $n ni {sysclk inputs[3] inputs[4] inputs[5]}} {
        lappend async_inputs $port
    }
    if {$dir in {OUT INOUT} && $n ne {pads[8]}} {
        lappend async_outputs $port
    }
}
set_max_delay -datapath_only 20.833 -from $async_inputs -to [get_clocks]
set_max_delay -datapath_only 20.833 -from [get_clocks] -to $async_outputs
set_max_delay -datapath_only 20.833 -from $async_inputs -to $async_outputs
set btnmeta [get_cells -hier -filter {NAME =~ button*meta_reg || NAME =~ button*stable_reg}]
if {[llength $btnmeta] != 4} {error "Missing physical button synchronizers $btnmeta"}
set_property ASYNC_REG TRUE $btnmeta
set lock_sync [get_cells {lock_meta_reg clock_ready_reg}]
if {[llength $lock_sync] != 2} {error "Missing reference startup synchronizer"}
set_property ASYNC_REG TRUE $lock_sync
