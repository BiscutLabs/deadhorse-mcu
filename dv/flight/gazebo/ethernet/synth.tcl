# Run in a build directory. Both checkpoints are external bench logic.
if {$argc != 3} {error "expected ethernet|fixture, emitted directory and output DCP"}
lassign $argv type dir output
set_part xc7a200tsbg484-1
if {$type eq "ethernet"} {
    read_verilog [file join $dir GazeboEthernet.v]
    set top GazeboEthernet
} elseif {$type eq "fixture"} {
    read_verilog -sv [glob -directory $dir *.sv]
    set top ReloadableStreamBench
} else {error "unknown bench module"}
synth_design -top $top -part xc7a200tsbg484-1 -mode out_of_context
write_checkpoint $output
