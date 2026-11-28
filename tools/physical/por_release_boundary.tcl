# PLAN06 signoff-screen overlay. Run after clocks and parasitics are loaded.
# This event represents a single asynchronous rising release, and must never
# be passed to clock-tree synthesis or included in design clock counts.
proc por_release_coverage {output bypass} {
    set src [get_pins {i_chip_core.soc.por/supplyReset_n}]
    set bypass_pad [get_ports {input_PAD[2]}]
    if {[llength $src] != 1 || [llength $bypass_pad] != 1} {
        error "Missing or ambiguous POR output/bypass pad"
    }
    set paths_by_domain [dict create]
    foreach ep [get_fanout -from $src -flat -endpoints_only -trace_arcs all] {
        set name [get_full_name $ep]
        if {![regexp {^(.+)/RN$} $name -> inst]} {error "Unexpected POR endpoint $name"}
        set cp [get_pins -quiet [list $inst/CLK $inst/CLKN]]
        if {[llength $cp] != 1} {error "Missing or ambiguous sink clock on $inst"}
        set clocks [get_property $cp clocks]
        if {[llength $clocks] != 1} {error "No single clock for $inst"}
        dict lappend paths_by_domain [get_full_name $clocks] $ep
    }
    if {[lsort [dict keys $paths_by_domain]] ne {aon main tck usb}} {
        error "Unexpected POR receiving domains"
    }
    set_case_analysis $bypass $bypass_pad
    # Screen the assumed boundary-slew envelope (ns) against unchanged
    # recovered Liberty arcs. Physical output slew is a characterization item.
    set_assigned_transition -rise -min 0 $src
    set_assigned_transition -rise -max 3 $src
    set f [open $output w]
    puts $f "clock\tendpoint\trole\tperiod_ns\tslack_ns"
    dict for {domain endpoints} $paths_by_domain {
        # Independent release has no known phase. One event can fall on either
        # side of a receiving edge. Use a pessimistic whole-period envelope
        # on both sides, independently for each domain. Never claim that POR
        # has this period, or that a chosen clock edge predicts POR release.
        set period [get_property [get_clocks $domain] period]
        create_clock -name por_release_event -period $period $src
        set event [get_clocks por_release_event]
        set_propagated_clock $event
        set_clock_latency -source -early [expr {-$period}] $event
        set_clock_latency -source -late $period $event
        foreach {polarity role} {min_rise removal max_rise recovery} {
            set paths [find_timing_paths -from $src -to $endpoints -path_delay $polarity \
                -group_path_count [expr {2*[llength $endpoints]}] -endpoint_path_count 1]
            set expected [expr {$bypass ? 0 : [llength $endpoints]}]
            if {[llength $paths] != $expected} {error "Wrong $domain $role coverage"}
            foreach path $paths {
                if {[get_full_name [get_property $path startpoint]] ne [get_full_name $src]
                    || [$path check_role] ne $role} {error "Unexpected POR path"}
                set end [get_full_name [get_property $path endpoint]]
                puts $f "$domain\t$end\t$role\t$period\t[get_property $path slack]"
            }
        }
        report_slews $src
        delete_clock $event
    }
    close $f
}
