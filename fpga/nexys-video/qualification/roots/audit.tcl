# The only asynchronous data sampling admitted below is the remote permission
# at each of two identical epoch heads. Both levels are held until a shared
# cancellation. Their conjunction can only rise during release and only fall
# during cancellation. Local cancellation also independently closes admission.
set_param general.maxThreads 3
open_checkpoint [lindex $argv 0]
set mode [lindex $argv 1]
set root core/soc/resetDomains
set pin $root/pin
set ar $pin/ar/second_reg
set br $pin/br/second_reg
set warm $root/released_warmMain_r
set divrel core/soc/clocks/dividerRelease
set boot core/soc/clocks/bootstrap/stable_reg
set main_done core/soc/clocks/executor/mainDone_reg
set aon_ready $root/released_consumerAon_aonConsumerRelease/release_stage_1_reg
set on core/soc/digital/subsystem/oscillator/control/on_reg
set cpu {button[0].stable_reg}
set por core/soc/por/released_reg
set pairs [list \
    [list $pin/ar/first_reg $ar main8 FDCE] [list $pin/br/first_reg $br aon FDCE] \
    [list $pin/ab/metastable_reg $pin/ab/stable_reg aon FDCE] \
    [list $pin/ba/metastable_reg $pin/ba/stable_reg main8 FDCE] \
    [list $divrel/metastable_reg $divrel/stable_reg mmcm48 FDRE] \
    [list osc_enable_meta_reg osc_enable_sync_reg mmcm48 FDRE] \
    [list $warm/first_reg $warm/second_reg main8 FDCE]]

proc one_pin {name} {
    set result [get_pins -quiet $name]
    if {[llength $result] != 1} {error "Missing or ambiguous pin $name"}
    return $result
}

# Enumerate the physical Boolean cone, including tied pins. Also reject any
# unmodeled combinational source even if its value cancels in the truth table.
proc truth {dest regs expression} {
    global forced memo relevant
    set ep [one_pin $dest]
    set sources {}
    foreach reg $regs {lappend sources [one_pin $reg/C]}
    set found [all_fanin -flat -startpoints_only -to $ep]
    if {[lsort $found] ne [lsort $sources]} {error "$dest: expected $sources, found $found"}
    array unset relevant
    foreach cell [all_fanin -flat -only_cells -to $ep] {set relevant($cell) 1}
    set output [driver $ep]
    if {$output eq ""} {error "No logic driver for $dest"}
    for {set pattern 0} {$pattern < (1 << [llength $regs])} {incr pattern} {
        array unset forced
        array unset memo
        set i 0
        foreach reg $regs {
            set bit($i) [expr {($pattern >> $i) & 1}]
            set forced([one_pin $reg/Q]) $bit($i)
            incr i
        }
        set actual [cv $output]
        set wanted [expr $expression]
        if {$actual ne $wanted} {error "$dest: pattern $pattern gives $actual, wanted $wanted"}
    }
    puts "TRUTH $dest inputs={$regs} function={$expression}"
}

proc controlling {dest source value expected} {
    global forced memo relevant
    set ep [one_pin $dest]
    array unset forced
    array unset memo
    array unset relevant
    foreach c [all_fanin -flat -only_cells -to $ep] {set relevant($c) 1}
    set forced([one_pin $source]) $value
    if {[cv [driver $ep]] ne $expected} {error "$source=$value does not force $dest=$expected"}
    puts "CONTROLLING $source=$value $dest=$expected"
}

if {$mode eq "structure"} {
    source [file join [file dirname [file dirname [file normalize [info script]]]] sram_logic.tcl]
    foreach pair $pairs {
        lassign $pair head tail clock ref
        foreach cell [list $head $tail] {
            set obj [get_cells $cell]
            if {[get_property REF_NAME $obj] ne $ref || ![get_property ASYNC_REG $obj] ||
                [get_clocks -of_objects [one_pin $cell/C]] ne $clock} {error "Unqualified $cell"}
            truth $cell/CE {} {1}
        }
        if {[get_property LOC [get_cells $head]] ne [get_property LOC [get_cells $tail]] ||
            [all_fanout -flat -endpoints_only -from [one_pin $head/Q]] ne "$tail/D"} {
            error "Unisolated or separated synchronizer $head -> $tail"
        }
        puts "PAIR $head $tail clock=$clock slice=[get_property LOC [get_cells $head]]"
    }
    foreach {local chain peer direction cold} [list $ar ar $br ba Main $br br $ar ab Aon] {
        set first $pin/$chain/first_reg
        truth $first/D {} {1}
        truth $local/D [list $first] {$bit(0)}
        foreach c [list $first $local] {truth $c/CLR [list $cpu $por] {$bit(0) || !$bit(1)}}
        set head $pin/$direction/metastable_reg
        set tail $pin/$direction/stable_reg
        set coldreg $root/released_cold${cold}_r/second_reg
        truth $head/D [list $local $peer] {$bit(0) && $bit(1)}
        truth $tail/D [list $local $head] {$bit(0) && $bit(1)}
        foreach c [list $head $tail] {truth $c/CLR [list $coldreg] {!$bit(0)}}
        if {$chain eq "ar"} {
            truth $pin/aOpen [list $local $tail $coldreg] {$bit(0) && $bit(1) && $bit(2)}
        } else {
            # The optimized AON hierarchy pin carries the active-high March
            # clear. Bind its polarity to the physical consumer, not its name.
            set clear core/soc/digital/subsystem/bist/a/clear
            if {[driver [one_pin $pin/bOpen]] ne [driver [one_pin $clear]]} {error "AON fence wiring changed"}
            truth $clear [list $local $tail $coldreg] {!($bit(0) && $bit(1) && $bit(2))}
        }
    }
    truth $divrel/metastable_reg/D [list $boot $br] {$bit(0) && $bit(1)}
    truth $divrel/stable_reg/D [list $divrel/metastable_reg] {$bit(0)}
    truth osc_enable_meta_reg/D [list $on $aon_ready $boot $br] {$bit(0) || !($bit(1) && $bit(2) && $bit(3))}
    # Prove the controlling value with all other inputs independently unknown
    # through the actual LUTs, including intermediate/reconvergent logic.
    controlling osc_enable_meta_reg/D $br/Q 0 1
    truth osc_enable_sync_reg/D {osc_enable_meta_reg} {$bit(0)}
    truth $warm/first_reg/D [list $aon_ready $boot $br $main_done] {$bit(0) && $bit(1) && $bit(2) && $bit(3)}
    truth $warm/second_reg/D [list $warm/first_reg] {$bit(0)}
    truth $on/PRE [list $root/released_coldAon_r/second_reg] {!$bit(0)}
    truth $boot/CLR [list $root/released_coldAon_r/second_reg] {!$bit(0)}
    truth board_up_reg/CLR {clock_ready_reg} {!$bit(0)}
    foreach c [list $on $aon_ready $boot $br $main_done] {
        if {[get_clocks -of_objects [one_pin $c/C]] ne "aon"} {error "Unknown eligibility clock at $c"}
    }
    # With a locked MMCM, board_up only rises. Before its one startup
    # transition, POR is already held clear irrespective of supply threshold
    # or button. Thus the startup edge cannot make POR.Q fall.
    controlling board_up_reg/D board_up_reg/Q 1 1
    controlling $por/CLR board_up_reg/Q 0 1
    foreach c [list board_up_reg $por] {
        if {[get_property REF_NAME [get_cells $c]] ne "FDCE" ||
            [get_property INIT [get_cells $c]] ne "1'b0"} {error "Unknown initialization $c"}
    }
    truth clock_ready_reg/D {lock_meta_reg} {$bit(0)}
    truth lock_meta_reg/D {} {1}
    foreach cell {clock_ready_reg lock_meta_reg} {
        set end [one_pin $cell/CLR]
        if {[all_fanin -flat -startpoints_only -to $end] ne "mmcm/LOCKED"} {error "Unreviewed lock source $cell"}
        array unset relevant
        foreach c [all_fanin -flat -only_cells -to $end] {set relevant($c) 1}
        foreach {locked clear} {0 1 1 0} {
            array unset forced
            array unset memo
            set forced(mmcm/LOCKED) $locked
            if {[cv [driver $end]] ne $clear} {error "Wrong loss-of-lock polarity at $end"}
        }
    }
    if {[all_fanout -flat -endpoints_only -from [one_pin osc_enable_sync_reg/Q]] ne "source_gate/CE0"} {
        error "Oscillator output bypasses its clock buffer or has other consumers"
    }
    report_cdc -details -file cdc.rpt
} else {
    if {![string is integer -strict $mode] || $mode < 0 || $mode > 5} {error "Unknown phase $mode"}
    reset_timing
    config_timing_analysis -enable_preset_clear_arcs true
    create_clock -name board100 -period 10 [get_ports sysclk]
    create_clock -name tck -period 1000 [get_ports {inputs[3]}]
    set div [get_cells -hier -filter {REF_NAME == OscDivider}]
    set first [expr {1+2*$mode}]
    create_generated_clock -name main8 -source [one_pin $div/level_reg/C] \
        -edges [list $first [expr {$first+6}] [expr {$first+12}]] [one_pin $div/buffer/O]
    # /24 is a superset of both real /1464 edges (1464/24 is odd).
    # Vivado can fully expand every raw/AON/POR/main edge in this smaller grid.
    create_generated_clock -name aon -source [one_pin lf_level_reg/C] -edges {23 47 71} [one_pin lf_buf/O]
    create_generated_clock -name por -source [one_pin por_level_reg/C] -edges {47 95 143} [one_pin por_buf/O]
    set io [get_ports -filter {DIRECTION != OUT && NAME != sysclk && NAME != inputs[3]}]
    set_input_delay -clock board100 -min 0 $io
    set_input_delay -clock board100 -max 0 $io
    # The raw grid exists only while the MMCM is locked. clock_ready falls
    # exclusively on lock loss and clears board_up. Its rising Q cannot assert
    # board_up/CLR. Keep board_up, both buttons, POR assertion, and all ordinary
    # internal register launches live. The separate POR gate exhausts the
    # threshold unknown at all three physical supply levels.
    set_case_analysis 1 [one_pin clock_ready_reg/Q]
    set_false_path -from [one_pin board_up_reg/C] -fall_through [one_pin $por/Q]
    set threshold [one_pin core/soc/digital/subsystem/powerReset/control/active_reg/Q]
    set evidence [open timing.tsv w]
    puts $evidence "threshold\tphase\tendpoint\tanalysis\tlaunch\tsource_clock\tdestination_clock\trequirement_ns\tslack_ns"
    foreach value {0 1} {
        set_case_analysis $value $threshold
        # The CPU button releases on its falling Q; POR releases on its rising Q.
        # Both deassert the physical CLR. Exhaust both launches before using
        # whichever representative report_cdc names for this clock pair.
        foreach {branch destination} {ar main8 br aon} {
            set ep [one_pin $pin/$branch/first_reg/CLR]
            foreach {reg edge} [list $cpu -fall_through $por -rise_through] {
                set launch [one_pin $reg/C]
                foreach delay {min max} {
                    set p [get_timing_paths -quiet -from $launch $edge [one_pin $reg/Q] \
                        -fall_to $ep -delay_type $delay -max_paths 1]
                    if {[llength $p] != 1 || [get_property STARTPOINT_PIN $p] ne $launch ||
                        [get_property ENDPOINT_PIN $p] ne $ep ||
                        [get_property STARTPOINT_CLOCK $p] ne "por" ||
                        [get_property ENDPOINT_CLOCK $p] ne $destination ||
                        [get_property EXCEPTION $p] ne "" || [get_property SLACK $p] < 0} {
                        error "Unqualified reset release $launch -> $ep ($value/$mode/$delay)"
                    }
                    puts $evidence [join [list $value $mode $ep cause_$delay $launch por $destination \
                        [get_property REQUIREMENT $p] [get_property SLACK $p]] "\t"]
                }
            }
        }
        # A brownout asserting POR asynchronously clears BR. This independently
        # forces the oscillator ON. Three parallel paths also force ON, but
        # can arrive later. Time the controlling path for either brown-button
        # polarity; then remove only the three same-direction reconvergences.
        set button [one_pin {button[1].stable_reg/C}]
        set enable [one_pin osc_enable_meta_reg/D]
        set guarded [get_timing_paths -quiet -from $button -fall_through [one_pin $por/Q] \
            -fall_through [one_pin $br/Q] -rise_to $enable -delay_type max -max_paths 1]
        if {[llength $guarded] != 1 || [get_property SLACK $guarded] < 0 ||
            abs([get_property REQUIREMENT $guarded]-20.833333) > 0.001 ||
            [get_property STARTPOINT_CLOCK $guarded] ne "por" ||
            [get_property ENDPOINT_CLOCK $guarded] ne "mmcm48"} {error "Brownout oscillator override timing failed"}
        puts $evidence [join [list $value $mode $enable brownout_override $button por mmcm48 \
            [get_property REQUIREMENT $guarded] [get_property SLACK $guarded]] "\t"]
        if {$value == 0} {
            foreach {way reg} [list -fall_through $boot -fall_through $aon_ready -rise_through $on] {
                set_false_path -setup -from $button -fall_through [one_pin $por/Q] $way [one_pin $reg/Q] -rise_to $enable
            }
        }
        foreach pair $pairs {
            lassign $pair head tail clock ref
            foreach cell [list $head $tail] {
                set pins {D}
                if {$cell in [list $pin/ar/first_reg $pin/br/first_reg]} {set pins {}}
                if {[string match "$pin/*" $cell]} {lappend pins CLR}
                foreach terminal $pins {
                    set endpoint [one_pin $cell/$terminal]
                    foreach kind {min max} {
                        set path [get_timing_paths -quiet -to $endpoint -delay_type $kind -max_paths 1]
                        if {[llength $path] != 1} {error "Missing $endpoint $kind path"}
                        set launch [get_property STARTPOINT_PIN $path]
                        set src [get_property STARTPOINT_CLOCK $path]
                        set dest [get_property ENDPOINT_CLOCK $path]
                        set req [get_property REQUIREMENT $path]
                        set slack [get_property SLACK $path]
                        puts $evidence [join [list $value $mode $endpoint $kind $launch $src $dest $req $slack] "\t"]
                        if {$dest ne $clock || $src ni {por aon main8 mmcm48}} {error "Unexpected clocks $src -> $dest at $endpoint"}
                        set crossing [expr {($cell eq "$pin/ab/metastable_reg" && $launch eq "$ar/C") ||
                                             ($cell eq "$pin/ba/metastable_reg" && $launch eq "$br/C")}]
                        if {$slack < 0 && !($crossing && $mode == 5 && $terminal eq "D" &&
                                            $kind eq "min" && abs($req) < 0.001)} {
                            report_timing -of_objects $path -file failure.rpt
                            error "Unqualified $launch -> $endpoint $kind slack=$slack"
                        }
                        if {$slack < 0} {
                            # A first stage is allowed to resolve either value
                            # at coincident edges. Time every other hold path
                            # after taking out only this remote register.
                            set_false_path -hold -from [one_pin $launch] -to $endpoint
                            set other [get_timing_paths -quiet -to $endpoint -delay_type min -max_paths 1]
                            if {[llength $other] != 1 || [get_property SLACK $other] < 0} {
                                error "Additional unqualified hold path to $endpoint"
                            }
                            puts $evidence [join [list $value $mode $endpoint remaining_min \
                                [get_property STARTPOINT_PIN $other] [get_property STARTPOINT_CLOCK $other] \
                                [get_property ENDPOINT_CLOCK $other] [get_property REQUIREMENT $other] \
                                [get_property SLACK $other]] "\t"]
                        }
                    }
                }
            }
        }
    }
    close $evidence
}
set receipt [open pass.txt w]
puts $receipt "PASS $mode"
close $receipt
