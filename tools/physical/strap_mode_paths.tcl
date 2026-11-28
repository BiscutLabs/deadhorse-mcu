# Read-only differential STA on the shared BOOT_MODE/GPIO1 package pad.
# The Python driver defines the mode list and authenticates both maps.
set pad [get_ports {bidir_PAD[2]}]
set ends [get_fanout -from $pad -flat -endpoints_only -trace_arcs all]
set samples {}
set identities [open "$work/identities.tsv" w]
puts $identities "endpoint\torigin"
foreach e $ends {
    set name [get_full_name $e]
    if {![dict exists $candidate_roles $name]} {error "Unclassified GPIO1 sink $name"}
    set origin [dict get $candidate_roles $name]
    if {$origin eq "boot"} {lappend samples $name}
    puts $identities "$name\t$origin"
}
close $identities
if {[llength $samples] != 1 || [llength $ends] != 6} {error "Ambiguous shared pad endpoints"}
set sample [lindex $samples 0]
set f [open "$work/paths.tsv" w]
puts $f "case\tlaunch_clock\tpolarity\tstart\tend\trole\tslack"
proc pad_paths {name} {
    global f pad ends
    foreach source {main aon} {
        foreach delay {min_rise max_rise min_fall max_fall} {
            set paths [find_timing_paths -from [get_clocks $source] -through $pad -to $ends \
                -path_delay $delay -group_path_count 32 -endpoint_path_count 1]
            foreach p $paths {
                puts $f [join [list $name $source $delay \
                    [get_full_name [get_property $p startpoint]] \
                    [get_full_name [get_property $p endpoint]] \
                    [$p check_role] [get_property $p slack]] "\t"]
            }
        }
    }
    flush $f
}
pad_paths base
foreach mode $modes {
    # Identify the boot sampler by its unique reachable placed origin, never
    # by a guessed correspondence between unrelated generated instance IDs.
    set input [open [dict get $overlays $mode]]
    set overlay [read $input]
    close $input
    set bound [string map [list $mapped_sample $sample] $overlay]
    set saved [open "$work/$mode.sdc" w]
    puts -nonewline $saved $bound
    close $saved
    source "$work/$mode.sdc"
    pad_paths $mode
}
# The invalid whole-pad clamp must remove the previously observed live arcs.
set_case_analysis 0 $pad
pad_paths whole-pad-fault
close $f
puts STRAP_STA_COMPLETE
