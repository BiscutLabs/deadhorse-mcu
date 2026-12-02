# Read-only pin access on the production placement. TEST_UNUSED connects the two
# unbonded analog status outputs to fixture loads in memory for this run only.
read_db $::env(ODB)
set b [ord::get_db_block]
if {[info exists ::env(TEST_UNUSED)]} {
 foreach {kind port} {por powerOn_n lf ready} {
  set inst [$b findInst i_chip_core.soc.$kind]
  set out [$inst findITerm $port]
  if {[$out getNet] ne "NULL"} {error "Expected unused production output $port"}
  set n [odb::dbNet_create $b fixture_$port]
  $out connect $n
  set found 0
  foreach c [$b getInsts] {
   if {![$c isPlaced] || ![string match gf180mcu_fd_sc_mcu7t5v0__* [[$c getMaster] getName]]} {continue}
   foreach ip [$c getITerms] {
    set old [$ip getNet]
    if {$old eq "NULL" || [$old isSpecial] || [$old getTermCount]<3 || [[$ip getMTerm] getIoType] ne "INPUT" || [[$ip getMTerm] getSigType] ne "SIGNAL"} {continue}
    $ip connect $n
    set found 1
    break
   }
   if {$found} {break}
  }
  if {!$found} {error "Missing fixture receiver"}
 }
}
pin_access -verbose 1
set cnt [dict create]
foreach ap [$b getAccessPoints] {
 set mp [$ap getMPin]
 if {$mp eq "NULL"} {continue}
 set mt [$mp getMTerm]
 set macro [[$mt getMaster] getName]
 if {$macro ni {PorBrownoutMacro LfRcMacro}} {continue}
 set key [list $macro [$mt getName] [[$ap getLayer] getName]]
 dict incr cnt $key
}
set total 0
foreach kind {lf por} {
 set inst [$b findInst i_chip_core.soc.$kind]
 foreach it [$inst getITerms] {
  set mt [$it getMTerm]
  if {[$mt getSigType] in {GROUND POWER}} {continue}
  set macro [[$mt getMaster] getName]
  set n [$it getNet]
  set counts {}
  dict for {key val} $cnt {if {[lrange $key 0 1] eq [list $macro [$mt getName]]} {lappend counts [list [lindex $key 2] $val]}}
  puts "ANALOG_ACCESS $macro/[$mt getName] $counts"
  if {!([llength $counts] || ($n eq "NULL" && ![info exists ::env(TEST_UNUSED)]))} {error "Missing pin access for $macro/[$mt getName]"}
  incr total
 }
}
if {$total!=16} {error "Unexpected analog pin inventory"}
