# Loaded by the pinned corner.tcl after read_spefs; never attach to placement/CTS.
if {![info exists ::env(_CURRENT_SPEF_BY_CORNER)] || ![file isfile $::env(_CURRENT_SPEF_BY_CORNER)]} {
    error "Routed timing needs the extracted top-level SPEF for this corner"
}
set dest [file join $p06_dir $corner_name]
file mkdir $dest
set f [open [file join $dest spef.tsv] w]
puts $f "$corner_name\t[file normalize $::env(_CURRENT_SPEF_BY_CORNER)]"
close $f
set f [open [file join $dest register-drivers.tsv] w]
foreach d {main aon usb tck} {
    foreach pin [all_registers -clock $d -output_pins] {puts $f "$d\t[get_full_name $pin]"}
}
close $f
set f [open [file join $dest worst.tsv] w]
set fp [open [file join $dest worst-pins.tsv] w]
puts $f "domain\trole\tgroup\tstart\tend\tslack_ns"
foreach domain {main aon usb tck} {
    set data [all_registers -clock $domain -data_pins]
    set reset [all_registers -clock $domain -async_pins]
    if {![llength $data] || ![llength $reset]} {error "Missing capture domain $domain"}
    foreach {group targets} [list data $data asynchronous $reset] {
        foreach delay {max min} {
            if {$group eq "data"} {set expected [expr {$delay eq "max" ? "setup" : "hold"}]} else {
                set expected [expr {$delay eq "max" ? "recovery" : "removal"}]
            }
            set best ""; set worst 1e30
            foreach p [find_timing_paths -to $targets -path_delay $delay -sort_by_slack -group_path_count 1] {
                if {[$p check_role] eq $expected && [get_property $p slack] < $worst} {
                    set worst [get_property $p slack]
                    set best [join [list $domain $expected $group [get_full_name [get_property $p startpoint]] \
                        [get_full_name [get_property $p endpoint]] $worst] "\t"]
                    set best_pins [lmap pin [[$p path] pins] {get_full_name $pin}]
                }
            }
            if {$best eq ""} {set best [join [list $domain $expected $group "" "" unmeasured] "\t"]} else {
                foreach pin $best_pins {puts $fp "$domain\t$expected\t$pin"}
            }
            puts $f $best
        }
    }
}
close $f
close $fp
if {$corner_name in {max_ss_125C_3v00 min_ff_n40C_3v60}} {
    set tab [open $p06_classes]; gets $tab
    set launches {};set captures {};set legal {}
    while {[gets $tab line]>=0} {
        lassign [split $line "\t"] cls src sink
        dict set launches $cls $src 1;dict set captures $cls $sink 1
        dict set legal $cls [list $src $sink] 1
    }
    close $tab
    set ret [open [file join $dest reset-class-checks.tsv] w]
    puts $ret "class\tpolarity\trole\tstart\tend\tslack_ns"
    set totals [open [file join $dest reset-class-queries.tsv] w]
    puts $totals "class\tpolarity\tlaunches\tcaptures\tpaths\tunclassified"
    dict for {cls source_names} $launches {
        set source_pins {};set source_ports {}
        foreach name [dict keys $source_names] {
            if {[string first / $name]<0} {lappend source_ports $name} else {lappend source_pins $name}
        }
        set start {}
        if {[llength $source_pins]} {set start [chip_pins $source_pins]}
        if {[llength $source_ports]} {lappend start {*}[get_ports $source_ports]}
        if {[llength $start]!=[dict size $source_names]} {error "Lost mapped $cls launch"}
        set end [chip_pins [dict keys [dict get $captures $cls]]]
        foreach mode {max_rise max_fall min_rise min_fall} {
            set n 0;set bad 0
            foreach p [find_timing_paths -from $start -to $end -path_delay $mode \
                -group_path_count [expr {2*[llength $end]}] -endpoint_path_count 1] {
                set src [get_full_name [get_property $p startpoint]]
                set sink [get_full_name [get_property $p endpoint]]
                set role [$p check_role]
                set tag $cls
                if {![dict exists $legal $cls [list $src $sink]] || $role ni {recovery removal}} {
                    set tag unclassified_$cls;incr bad
                }
                puts $ret [join [list $tag $mode $role $src $sink [get_property $p slack]] "\t"]
                incr n
            }
            puts $totals [join [list $cls $mode [llength $start] [llength $end] $n $bad] "\t"]
        }
    }
    close $ret;close $totals
}
report_parasitic_annotation -report_unannotated > [file join $dest annotation.rpt]
report_check_types -max_slew -max_capacitance -max_fanout -violators -digits 6 > [file join $dest electrical.rpt]
report_check_types -recovery -removal -min_pulse_width -min_period -clock_gating_setup -clock_gating_hold -violators -digits 6 > [file join $dest controls.rpt]
set por_net [get_nets -of_objects [get_pins {i_chip_core.soc.por/supplyReset_n}]]
if {[llength $por_net]!=1} {error "Missing or ambiguous routed POR net"}
report_net -digits 8 [get_full_name $por_net] > [file join $dest por-net.rpt]
foreach role {recovery removal} {
    report_check_types -$role -violators -format end -no_line_splits -digits 6 > [file join $dest $role.rpt]
}
source /work/tools/physical/por_release_boundary.tcl
por_release_coverage [file join $dest por-release.tsv] $p06_bypass
