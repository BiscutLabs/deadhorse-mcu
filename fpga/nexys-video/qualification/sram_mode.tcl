# See sram_qualify.py. Covers locked, powered operation, including modeled brownout. Physical supply or reference loss is outside retention.
# Execute from an isolated report directory. Each invocation starts from an unmodified checkpoint.
set_param general.maxThreads 6
set scriptRoot [file dirname [file normalize [info script]]]
source [file join $scriptRoot sram_logic.tcl]
if {[llength $argv] ni {2 3 4}} {error "Expected routed checkpoint, check mode, optional phase and main SRAM KiB"}
set checkpoint [file normalize [lindex $argv 0]]
set mode [lindex $argv 1]
set phase [expr {[llength $argv]>=3 ? [lindex $argv 2] : 0}]
set mainRamKiB [expr {[llength $argv]==4 ? [lindex $argv 3] : 16}]
if {$mainRamKiB ni {16 32}} {error "Unsupported main SRAM size: $mainRamKiB KiB"}
set mainBanks [expr {$mainRamKiB / 4}]
set expectedRams [expr {$mainBanks * 1024 + 512}]
if {$mode ni {structure hold ordinary bist transfer} || $phase ni {0 1 2 3 4 5}} {error "Invalid check group or phase"}
open_checkpoint $checkpoint
set route [report_route_status -return_string]
foreach {key marker} {total {# of routable nets} routed {# of fully routed nets} errors {# of nets with routing errors}} {
 if {![regexp -line [format {%s\.* *: *([0-9]+)} $marker] $route -> $key]} {error "Missing route status for $marker"}
}
if {$total<1 || $routed!=$total || $errors!=0} {error "Checkpoint routing incomplete ($routed/$total; errors=$errors)"}
reset_timing
config_timing_analysis -enable_preset_clear_arcs true
create_clock -name board100 -period 10 [get_ports sysclk]
create_clock -name tck -period 1000 [get_ports {inputs[3]}]
set div [get_cells -hier -filter {REF_NAME == OscDivider}]
proc one {objects description} {
 if {[llength $objects]!=1} {error "Expected one $description; found $objects"}
 return [lindex $objects 0]
}
proc named {pat} {return [one [get_pins -quiet -hier -filter "NAME =~ $pat"] $pat]}
set rn [expr {1+2*$phase}]
create_generated_clock -name main8 -source [get_pins $div/level_reg/C] -edges [list $rn [expr {$rn+6}] [expr {$rn+12}]] [get_pins $div/buffer/O]
# Shared raw48 startup resets both counters. Counted cycles are 24/732 to the
# first POR/LF rises, 48/1464 to the first falls. Edge 1 denotes raw index 0.
create_generated_clock -name aon -source [get_pins lf_level_reg/C] -edges {1463 2927 4391} [get_pins lf_buf/O]
create_generated_clock -name por -source [get_pins por_level_reg/C] -edges {47 95 143} [get_pins por_buf/O]
set rams [get_cells -hier -filter {REF_NAME == RAMD64E}]
if {[llength $rams]!=$expectedRams} {error "Unexpected writable primitive inventory: [llength $rams], expected $expectedRams"}
set bankNames [dict create]
foreach c $rams {
 if {![regexp {^(.+)/memory_ext/} $c whole bank]} {error "Writable RAM outside named bank: $c"}
 dict set bankNames $bank 1
}
if {[dict size $bankNames]!=$mainBanks+1} {error "Unexpected bank count"}
set causes [dict create]
dict set causes cpu [one [get_pins -quiet {button[0].stable_reg/Q}] cpu_button]
dict set causes brown [one [get_pins -quiet {button[1].stable_reg/Q}] brownout_button]
dict set causes por [named */por/released_reg/Q]
dict set causes ndm [named */dmcontrol_q_reg*ndmreset*/Q]
dict set causes manager [named */bist/hold_reg/Q]
foreach c [get_pins -hier -filter {NAME =~ */channel/held_reg/Q}] {
 dict set causes watchdog[incr wd] $c
}
if {![info exists wd] || $wd!=2} {error "Expected two watchdogs"}
foreach label {cpu brown} {
 set button [get_cells -of_objects [dict get $causes $label]]
 set c [get_pins $button/C]
 set reference [get_clocks -quiet -of_objects $c]
 if {[llength $reference]!=1 || [get_property NAME $reference] ne "por"} {error "Final button $label must launch on the POR clock"}
 if {$mode eq "structure"} {
  set probe [get_timing_paths -quiet -from $c -through [get_pins $button/Q] -max_paths 1]
  if {![llength $probe]} {error "No timing evidence for $label button launch"}
  set description [report_timing -of_objects $probe -return_string]
  if {![regexp {falling edge-triggered cell [^ ]+ clocked by por} $description]} {
   error "Final button $label must launch on the falling POR edge"
  }
  puts "BUTTON_CLOCK $label falling por"
  set n [expr {$label eq "cpu" ? 0 : 1}]
  set captured [one [get_cells -quiet [format {button[%d].captured_reg} $n]] "$label capture"]
  set meta [one [get_cells -quiet [format {button[%d].meta_reg} $n]] "$label metastability stage"]
  foreach stage [list $captured $meta] {
   set sourcePin [get_pins $stage/C]
   set stagePath [get_timing_paths -quiet -from $sourcePin -through [get_pins $stage/Q] -max_paths 1]
   if {![llength $stagePath] || ![regexp {falling edge-triggered cell [^ ]+ clocked by por} [report_timing -of_objects $stagePath -return_string]]} {
    error "Button stage $stage lacks its falling POR edge"
   }
  }
  if {[driver [get_pins $meta/D]] ne "$captured/Q" || [driver [get_pins $button/D]] ne "$meta/Q"} {
   error "Button $label has an unexpected synchronizer data connection"
  }
  set feedback [all_fanin -flat -startpoints_only -to [get_pins -of_objects $captured -filter {REF_PIN_NAME == D || REF_PIN_NAME == CE}]]
  if {[lsearch -exact $feedback $c]<0} {error "Button $label capture has no synchronized acknowledgement"}
 }
}
foreach ff {lf_level_reg por_level_reg} {
 set origin [driver [get_pins $ff/C]]
 if {$origin ne "raw_buf/O"} {error "Unexpected counter root for $ff: $origin"}
}
proc adjacent {phase launchOffset} {
 set n [expr {($phase-$launchOffset+6)%6}]
 if {$n==0} {set n 6}
 return [expr {$n*125.0/6.0}]
}
proc lead {kind label phase} {
 if {$kind eq "main"} {
  if {$label in {ndm manager}} {return 125.0}
  # Both POR falling and LF rising lie at phase 5 modulo 6.
  return [adjacent $phase 5]
 }
 if {$label in {cpu brown}} {return 250.0}
 if {$label in {watchdog1 watchdog2}} {return 30500.0}
 return [adjacent 5 $phase]
}
set modeOwners [dict create main [named */bist/mainOwn] aon [named */bist/aonOwn]]
set issues {}
proc fail {body} {global issues; lappend issues $body; puts "FAIL $body"}
proc zeroRefs {assigns} {
 global forced memo relevant
 array unset forced; array unset memo; array unset relevant
 dict for {reference value} $assigns {
  set origin [driver $reference]
  if {$origin eq ""} {error "No physical root for $reference"}
  set forced($origin) $value
  foreach c [all_fanout -flat -only_cells -from [get_pins $origin]] {set relevant($c) 1}
 }
}
# The only unclocked pin on each RAM is a disconnected, arcless device-model WADR7.
set unconnected [get_pins -of_objects $rams -filter {REF_PIN_NAME == WADR7}]
if {[llength $unconnected]!=$expectedRams || [llength [get_nets -quiet -segments -of_objects $unconnected]] || [llength [get_timing_arcs -quiet -of_objects $unconnected]]} {error "Unexpected WADR7 connectivity"}
set allw [get_pins -of_objects $rams -filter {REF_PIN_NAME == WE || REF_PIN_NAME == I || (REF_PIN_NAME =~ WADR* && REF_PIN_NAME != WADR7)}]
if {[llength $allw]!=9*$expectedRams} {error "Unexpected connected write-pin inventory"}
puts "CHECK $mode phase=$phase device=[get_property PART [current_design]] banks=[dict size $bankNames] write_pins=[llength $allw] checkpoint=$checkpoint"
if {$mode in {ordinary bist transfer}} {
 # The structural proof gives an independent controlling Boolean argument. Keep all
 # physical clock and combinational arcs. Ordinary owner flops can change arbitrarily
 # under reset; their CLR->Q arcs do not form part of this sufficient direct guard.
 # Preserve the direct brownout-button -> POR CLR -> POR Q -> physical permit chain.
 set porFF [get_cells -of_objects [dict get $causes por]]
 foreach {ref ap} {FDCE CLR FDPE PRE} {
  set filter "REF_NAME == $ref && NAME != $porFF"
  if {$mode eq "transfer"} {
   append filter { && NAME !~ */resetDomains/* && NAME !~ */distributedMain_mainConsumerRelease/* && NAME !~ */bist/mainOpen_release/* && NAME !~ */coldUp_coldAonConsumerRelease/* && NAME !~ */debugMainUp_coldMainConsumerRelease/*}
  }
  set modeled [get_cells -hier -filter $filter]
  set_disable_timing -from $ap -to Q $modeled
 }
}
if {$mode eq "structure"} {
 set porFF [get_cells -of_objects [dict get $causes por]]
 set clear [one [get_pins $porFF/CLR] "POR asynchronous assertion"]
 set board [named board_up_reg/Q]
 set threshold [named */powerReset/control/active_reg/Q]
 foreach setting {0 1} {
  zeroRefs [dict create [dict get $causes brown] 1 $board 1 $threshold $setting]
  set level [cv [driver $clear]]
  puts "BROWN_CLEAR threshold=$setting physical_level=$level"
  if {$level ne "1"} {fail "pressed brownout did not force POR clear for threshold setting $setting"}
 }
}
if {$mode eq "hold"} {
 # Reject any free DMI or unmodeled raw external launch to the writable array.
 set io [get_ports -filter {DIRECTION != OUT && NAME != sysclk && NAME != inputs[3]}]
 set_input_delay -clock board100 -min 0 $io
 set_input_delay -clock board100 -max 0 $io
 foreach source [list [get_clocks tck] $io] {
  set free [get_timing_paths -quiet -from $source -to $allw -delay_type min -max_paths 1]
  if {[llength $free]} {fail "independent external timing path [get_property STARTPOINT_PIN $free] -> [get_property ENDPOINT_PIN $free]"}
 }
 foreach {kind query} {main {NAME !~ */retained/*} aon {NAME =~ */retained/*}} {
  set scope [filter $rams $query]
  foreach {typ pinQuery} {enable {REF_PIN_NAME == WE} data {REF_PIN_NAME == I} address {REF_PIN_NAME =~ WADR* && REF_PIN_NAME != WADR7}} {
   set endpoints [get_pins -of_objects $scope -filter $pinQuery]
   set paths [get_timing_paths -quiet -to $endpoints -delay_type min -max_paths [llength $endpoints] -nworst 1]
   set audited [lsort -unique [get_property ENDPOINT_PIN $paths]]
   if {[llength $audited]!=[llength $endpoints]} {fail "$kind $typ hold coverage [llength $audited]/[llength $endpoints]"}
   set p [lindex $paths 0]
   set slack [get_property SLACK $p]
   puts "HOLD $phase $kind $typ covered=[llength $audited] slack=$slack first=[get_property STARTPOINT_PIN $p] last=[get_property ENDPOINT_PIN $p]"
   report_timing -of_objects $p -file hold-$phase-$kind-$typ.rpt
   if {$slack<0} {fail "$kind $typ hold $slack"}
  }
 }
} else {
 dict for {bank dummy} $bankNames {
  set kind [expr {[string match */retained/* $bank] ? "aon" : "main"}]
  set key [file tail $bank]
  if {$kind eq "aon"} {set key retained}
  set cell [one [get_cells -quiet $bank] $bank]
  set eps [get_pins -of_objects [filter $rams "NAME =~ $bank/*"] -filter {REF_PIN_NAME == WE}]
  set expected [expr {$kind eq "aon" ? 512 : 1024}]
  if {[llength $eps]!=$expected} {error "Unexpected $bank physical write-enable count"}
  set permit [one [get_pins -quiet -of_objects $cell -filter {REF_PIN_NAME == fpgaWritePermit}] "$bank/permit"]
  set real [one [get_pins -quiet [driver $permit]] "driver for $permit"]
  set localOwner [dict get $modeOwners $kind]
  if {$kind eq "aon"} {
   set service [named */released_consumerAon_aonConsumerRelease/release_stage_1_reg/Q]
   set fence [named */resetDomains/pin/br/second_reg/Q]
  } else {
   set service [named */distributedMain_mainConsumerRelease/release_stage_1_reg/Q]
   set fence [named */bist/mainOpen_release/second_reg/Q]
  }
  if {$mode eq "structure"} {
   zeroRefs [dict create $permit 0]
   set bad {}
   foreach ep $eps {if {[cv [driver $ep]] ne "0"} {lappend bad $ep}}
   puts "DOMINATES $bank $real controls=[expr {[llength $eps]-[llength $bad]}]/[llength $eps]"
   if {[llength $bad]} {fail "$bank physical permit failed to force [llength $bad] enables, first [lindex $bad 0]"}
   foreach {role gate} [list ordinary $localOwner bist $fence] {
    zeroRefs [dict create $real 1 $service 0 $gate 0]
    set unresolved {}
    foreach ep $eps {if {[cv [driver $ep]] ne "0"} {lappend unresolved $ep}}
    puts "TRANSFER_DOMINATES $key $role off=[expr {[llength $eps]-[llength $unresolved]}]/[llength $eps]"
    if {[llength $unresolved]} {fail "$key $role live permit could bypass local cancellation"}
   }
   foreach label {cpu por ndm watchdog1 watchdog2 manager} {
    set src [dict get $causes $label]
    set assignments [dict create $src [expr {$label eq "por" ? 0 : 1}]]
    if {$label ni {por cpu}} {dict set assignments $localOwner 0}
    zeroRefs $assignments
    set result [cv $real]
    puts "CAUSE_DOMINATES $key $label permit=$result"
    if {$result ne "0"} {fail "$key $label failed to force physical permit"}
   }
   # A local destructive owner overrides warm reset; cold and the physical reset pin override both owners.
   set normal [dict create [dict get $causes cpu] 0 [dict get $causes por] 1 $localOwner 1]
   zeroRefs $normal
   if {[cv $real] ne "1"} {fail "$key independent local BIST eligibility unresolved"}
   dict set normal $localOwner 0
   foreach inactive {watchdog1 watchdog2 ndm manager} {dict set normal [dict get $causes $inactive] 0}
   zeroRefs $normal
   if {[cv $real] ne "1"} {fail "$key ordinary legal write eligibility unresolved"}
   continue
  }
  if {$mode eq "transfer"} {
   # Prove the release-side handoff even if the immediate raw inhibit has reopened.
   # The CPU button's shortest pulse lasts one POR period (1,000 ns); any subsequent
   # memory edge is later. The local guard is required before the pulse ends. A coincident release
   # is covered by the all-pin min check. The normal local release cannot reopen
   # until its qualified local edges, and a cancelled BIST cannot regain ownership.
   set_case_analysis 1 $real
   foreach {role guard} [list ordinary $service bist $fence] {
    set work [expr {$role eq "ordinary" ? [list cpu brown ndm watchdog1 watchdog2] : [list cpu brown]}]
    foreach label $work {
     set src [dict get $causes $label]
     set clk [get_pins [get_cells -of_objects $src]/C]
     set through [list -rise_through $src]
     if {$label eq "brown"} {lappend through -fall_through [dict get $causes por]}
     lappend through -fall_through $guard
     set paths [get_timing_paths -quiet -from $clk {*}$through -fall_to $eps -delay_type max -max_paths [llength $eps] -nworst 1]
     if {![llength $paths]} {fail "$key $role $label missing release handoff path"; continue}
     set distinct [lsort -unique [get_property ENDPOINT_PIN $paths]]
     if {[llength $distinct]!=[llength $eps]} {fail "$key $role $label handoff coverage [llength $distinct]/[llength $eps]"}
     set w [lindex $paths 0]
     set req [get_property REQUIREMENT $w]
     # A one-main-cycle synchronous NDM pulse has 125 ns separation. A watchdog
     # pulse lasts multiple AON cycles; the common 41.666 ns bound is conservative.
     set allowance [expr {$label in {cpu brown} ? 1000.0 : ($label eq "ndm" ? 125.0 : 41.666)}]
     set margin [expr {[get_property SLACK $w]+$allowance-$req}]
     puts "TRANSFER $key $role $label margin=$margin requirement=$req limit=$allowance data=[get_property DATAPATH_DELAY $w] endpoint=[get_property ENDPOINT_PIN $w]"
     report_timing -of_objects $w -file transfer-$key-$role-$label.rpt
     if {$margin<0} {fail "$key $role $label release handoff misses by [expr {-$margin}] ns"}
    }
   }
   continue
  }
  # Measure the physical reset assertion, separated only at the exact output whose controlling
  # role was established above. Static mode isolation must not remove the only cold/pin assertion path.
  set ownerDriver [one [get_pins -quiet [driver $localOwner]] "$kind physical owner"]
  set_case_analysis [expr {$mode eq "bist" ? 1 : 0}] $ownerDriver
  set work [expr {$mode eq "bist" ? [list cpu brown] : [list cpu brown ndm watchdog1 watchdog2 manager]}]
  foreach label $work {
   set src [dict get $causes $label]
   set sourceClock [get_pins [get_cells -of_objects $src]/C]
   set stages [list -rise_through $src]
   if {$label eq "brown"} {lappend stages -fall_through [dict get $causes por]}
   lappend stages -fall_through $real
   set p [get_timing_paths -quiet -from $sourceClock {*}$stages -fall_to $eps -delay_type max -max_paths [llength $eps] -nworst 1]
   if {![llength $p]} {fail "$key $label missing physical assertion path"; continue}
   set seen [lsort -unique [get_property ENDPOINT_PIN $p]]
   if {[llength $seen]!=[llength $eps]} {fail "$key $label physical assertion coverage [llength $seen]/[llength $eps]"}
   set worst [lindex $p 0]
   set slack [get_property SLACK $worst];set req [get_property REQUIREMENT $worst]
   # For main8 launches to main, raw period is not a legitimate next main capture.
   # For main->AON (AON envelope) and AON->main, use phase1 for the first possible 48-MHz interval.
   set limit [lead $kind $label $phase]
   # Vivado reports to 1 ps; the generated 30,500 ns period displays as
   # 30,500.002 ns on this device. Remove any positive rounding benefit.
   if {abs($req-$limit)>0.005} {fail "$key $label generated edge mismatch: $req expected $limit"}
   set slack [expr {$slack-max(0.0,$req-$limit)}]
   puts "SETUP $mode $phase $key $label covered=[llength $seen] slack=$slack req=$req data=[get_property DATAPATH_DELAY $worst] endpoint=[get_property ENDPOINT_PIN $worst]"
   report_timing -of_objects $worst -file setup-$mode-$phase-$key-$label.rpt
   if {$slack<0} {fail "$key $mode $label setup $slack"}
  }
 }
}
if {[llength $issues]} {error "[llength $issues] physical obligations failed"}
puts "PASS $mode phase=$phase"
exit
