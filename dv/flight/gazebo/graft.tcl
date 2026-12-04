# From the fresh firmware product directory. Arguments are emitted BenchNor,
# qualified 32 KiB base checkpoint and bitstream, emitted GazeboBench.
if {$argc!=5 || [lindex $argv 4] ni {--reloadable --legacy-fixed-firmware}} {
    error "Expected NOR emission or -, base DCP, bitstream, Gazebo emission, and an explicit fixture profile"
}
set gazeboEmit [file normalize [lindex $argv 3]]
set gazeboReloadable [expr {[lindex $argv 4] eq "--reloadable"}]
if {$gazeboReloadable && ([lindex $argv 4] ne "--reloadable" || [lindex $argv 0] ne "-")} {
    error "Reloadable fixture requires a combined emission and no fixed NOR"
}
set argv [list {*}[lrange $argv 0 2] --unified-sram]
set argc [llength $argv]
source [file join [file dirname [file normalize [info script]]] ../bench/graft.tcl]
