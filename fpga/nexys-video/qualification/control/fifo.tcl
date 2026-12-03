report_cdc -details -file fresh-cdc.rpt
report_bus_skew -file fresh-skew.rpt
set result [open routed.tsv w]
set ::seen {}
set f [open fresh-cdc.rpt r]
set report [read $f]
close $f
# A single remote permission register also crosses into the divided clock.
# Check its actual max-delay exception before the phase sweep replaces clocks.
time_leg core/soc/digital/subsystem/oscillator/control/permission_reg/C core/soc/clocks/executor/gate/valid/metastable_reg/D max
set done {}
foreach line [split $report "\n"] {
 if {![regexp {^\s*[0-9]+\s+(CDC-[0-9]+)\s+Critical\s+.+\s+(\S+)\s+(\S+)\s*$} $line -> id src dest]} {continue}
 if {![regexp {^(.*)/(reader|writer)/(sync/metastable_reg|head_reg)(?:\[([0-9:]+)\])?/D$} $dest -> root side kind indices]} {continue}
 set key [list $root $side $kind]
 if {[dict exists $done $key]} {continue}
 dict set done $key 1
 set remote [expr {$side eq "reader" ? "writer" : "reader"}]
 set base $root/$side
 if {$kind eq "sync/metastable_reg"} {
    foreach first [get_cells $base/sync/metastable_reg* -filter {REF_NAME =~ FD*}] {
        set second [string map {metastable_reg stable_reg} $first]
        foreach c [list $first $second] {
            node [get_pins $c/Q]
            local_timing $c
            foreach leg {C CE CLR D} {if {$leg ne "C"} {wire $c $leg}}
        }
        emit FAN $first/Q {*}[all_fanout -flat -endpoints_only -from [get_pins $first/Q]]
        # Only incoming path from the remote domain may be the Gray pointer bit.
        foreach p [all_fanin -flat -startpoints_only -to [get_pins $first/D]] {
          if {[string match "$root/$remote/*" $p]} {time_leg $p $first/D max}
        }
        foreach dir {min max} {time_leg $first/C $second/D $dir}
    }
 } else {
    set head $base/head_reg
    node [get_pins $head/Q]
    local_timing $head
    foreach leg {CE CLR D} {wire $head $leg}
    foreach p [all_fanin -flat -startpoints_only -to [get_pins $head/D]] {
      if {[string match "$root/$remote/*" $p]} {
        time_leg $p $head/D max
        set mem [exact [get_cells -of_objects $p] memory]
        emit FAN $mem/Q {*}[all_fanout -flat -endpoints_only -from [get_pins $mem/Q]]
        foreach leg {D CE R} {wire $mem $leg}
      }
    }
 }
}
set pg {}
foreach key [dict keys $done] {
 lassign $key root side kind
 set remote [expr {$side eq "reader" ? "writer" : "reader"}]
 set tag $root/$remote
 if {[dict exists $pg $tag]} {continue}
 dict set pg $tag 1
 foreach nn {binary_reg gray_reg canPush_reg} {
   foreach c [get_cells -quiet $tag/$nn* -filter {REF_NAME =~ FD*}] {
     foreach leg {D CE CLR R} {
       if {[llength [get_pins -quiet $c/$leg]]} {wire $c $leg}
     }
     node [get_pins $c/Q]
   }
 }
}
close $result
