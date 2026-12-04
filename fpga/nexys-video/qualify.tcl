# Keep reports on failure. Each unwaived finding prevents writing the bitstream.
report_utilization -file utilization.rpt
report_timing_summary -report_unconstrained -file timing.rpt
report_clock_interaction -file interactions.rpt
report_clock_utilization -file clock-utilization.rpt
report_cdc -details -file cdc.rpt
report_bus_skew -file bus-skew.rpt
report_methodology -file methodology.rpt
report_drc -file drc.rpt
report_exceptions -coverage -file exceptions.rpt
set issues {}
set stream [open timing.rpt r]
set timing_report [read $stream]
close $stream
if {![regexp {Unconstrained Path Table(.*?)\| Timing Details} $timing_report -> table]} {
    lappend issues "missing unconstrained path table"
} elseif {[regexp -line {^\(none\)} $table]} {
    lappend issues "unconstrained I/O or internal path"
}
set stream [open bus-skew.rpt r]
set skew [read $stream]
close $stream
if {![regexp {\(MET\)} $skew] || [regexp {\(VIOLATED\)} $skew]} {lappend issues "Gray bus skew"}
foreach delay {max min} {
    set paths [get_timing_paths -delay_type $delay -max_paths 1]
    if {![llength $paths] || [get_property SLACK $paths] < 0} {lappend issues "$delay slack"}
}
set check [check_timing -verbose -return_string]
set stream [open check-timing.rpt w]
puts $stream $check
close $stream
foreach group {no_clock constant_clock unconstrained_internal_endpoints loops latch_loops multiple_clock generated_clocks} {
    if {![regexp -line "checking $group \\(0\\)" $check]} {lappend issues $group}
}
if {[llength [get_cells -quiet -hier -filter {REF_NAME =~ LD*}]]} {lappend issues "inferred latch"}
foreach violation [concat [get_drc_violations -quiet] [get_methodology_violations -quiet]] {
    if {[get_property SEVERITY $violation] in {Error Critical {Critical Warning}}} {lappend issues $violation}
    # These warnings identify asynchronous control of an enabled memory
    # port. The chip must retain SRAM through a warm reset.
    if {[regexp {^(REQP-1839|REQP-1840|LUTLP-1)#} $violation]} {lappend issues $violation}
}
# Include RAMs and DSPs as well as fabric registers. Inspect each unique
# clock net once. TCK also uses a global buffer after its waived input stub.
set clock_pins [get_pins -hier -filter {IS_CLOCK == 1 && IS_LEAF == 1 && DIRECTION == IN}]
foreach net [get_nets -of_objects $clock_pins] {
    set cp [get_pins -leaf -of_objects $net -filter {IS_CLOCK == 1 && DIRECTION == IN}]
    set consumers [get_cells -quiet -of_objects $cp -filter {REF_NAME =~ FD* || REF_NAME =~ RAM* || REF_NAME =~ SRL* || REF_NAME =~ FIFO* || REF_NAME =~ DSP*}]
    if {![llength $consumers]} {continue}
    set nets [get_nets -segments -of_objects $cp]
    if {[llength [get_cells -quiet -of_objects [get_pins -quiet -leaf -of_objects $nets -filter {DIRECTION == OUT}] -filter {REF_NAME == GND}]]} {
        # A tied-low clock on an entirely combinational multiplier is unused.
        foreach c $consumers {
            # Vivado grounds the unused second port of a single-port RAM.
            # Require disabled B reads/writes and EN, and a live A clock.
            if {[get_property REF_NAME $c] in {RAMB36E1 RAMB18E1}} {
                set a [get_nets -segments -of_objects [get_pins $c/CLKARDCLK]]
                set ben [get_nets -segments -of_objects [get_pins $c/ENBWREN]]
                if {[get_property READ_WIDTH_B $c] == 0 && [get_property WRITE_WIDTH_B $c] == 0 &&
                    [llength [get_pins -quiet -leaf -of_objects $a -filter {REF_PIN_NAME == O && REF_NAME =~ BUFG*}]] &&
                    [llength [get_pins -quiet -leaf -of_objects $ben -filter {DIRECTION == OUT && REF_NAME == GND}]]} {continue}
            }
            if {[get_property REF_NAME $c] ne "DSP48E1" ||
                [get_property AREG $c] != 0 || [get_property BREG $c] != 0 ||
                [get_property MREG $c] != 0 || [get_property PREG $c] != 0} {
                lappend issues "unexpected constant clock at $c"
                continue
            }
            foreach ce [get_pins -of_objects $c -filter {REF_PIN_NAME =~ CE*}] {
                set enable [get_nets -segments -of_objects $ce]
                set ground [get_pins -quiet -leaf -of_objects $enable -filter {DIRECTION == OUT && REF_NAME == GND}]
                if {![llength $ground]} {lappend issues "enabled pipeline with constant clock at $ce"}
            }
        }
        continue
    }
    set global [get_pins -leaf -of_objects $nets -filter {REF_PIN_NAME == O && REF_NAME =~ BUFG*}]
    if {![llength $global]} {lappend issues "non-global clock at $net"; break}
}
# Reopen the immutable image for the physically scoped CDC and SRAM checks.
# No Vivado waiver removes a row from the raw inventory used for comparison.
if {![info exists mainRamKiB]} {set mainRamKiB 16}
set fixtureArgs {}
if {[info exists gazeboStream] && $gazeboStream} {lappend fixtureArgs --gazebo-crsf}
if {[info exists gazeboReloadable] && $gazeboReloadable} {lappend fixtureArgs --gazebo-reloadable}
if {[catch {exec python [file join $board qualification check.py] $checkpoint [file normalize cdc.rpt] [file normalize qualification] --main-sram-kib $mainRamKiB {*}$fixtureArgs > physical.log 2>@1}]} {
    lappend issues "physical qualification or unwaived critical CDC (see qualification/result.json and physical.log)"
}
if {[llength $issues]} {error "FPGA qualification failed: $issues"}
