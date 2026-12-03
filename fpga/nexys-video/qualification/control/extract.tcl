# FIFO checks use the checkpoint constraints. Later phase sweeps replace the clocks in memory.
if {$argc != 2} {error "expected routed checkpoint and report directory"}
set source_dir [file dirname [file normalize [info script]]]
set checkpoint [file normalize [lindex $argv 0]]
set output_dir [file normalize [lindex $argv 1]]
set_param general.maxThreads 4
open_checkpoint $checkpoint
source [file join $source_dir netlist.tcl]
foreach name {fifo warm levels} {
    set part_dir [file join $output_dir $name]
    file mkdir $part_dir
    cd $part_dir
    source [file join $source_dir $name.tcl]
}
