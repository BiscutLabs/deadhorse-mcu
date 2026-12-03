set_param general.maxThreads 3
open_checkpoint [lindex $argv 0]
reset_timing
config_timing_analysis -enable_preset_clear_arcs true
create_clock -name board100 -period 10 [get_ports sysclk]
set div [get_cells -hier -filter {REF_NAME == OscDivider}]
create_generated_clock -name main8 -source [get_pins $div/level_reg/C] -divide_by 6 [get_pins $div/buffer/O]
create_generated_clock -name aon -source [get_pins lf_level_reg/C] -edges {1463 2927 4391} [get_pins lf_buf/O]
create_generated_clock -name por -source [get_pins por_level_reg/C] -edges {47 95 143} [get_pins por_buf/O]
set src [get_pins {button[0].stable_reg/C}]
set q [get_pins {button[0].stable_reg/Q}]
set ls [get_pins -hier -filter {REF_PIN_NAME == CLR && (NAME =~ */resetDomains/aon/*_reg/CLR || NAME =~ */resetDomains/released_warmMain_r/*_reg/CLR || NAME =~ */resetDomains/pin/ar/*_reg/CLR || NAME =~ */resetDomains/pin/br/*_reg/CLR)}]
if {[llength $ls] != 8} {error "unexpected root count [llength $ls]: $ls"}
set failed {}
foreach d $ls {
 set_max_delay -datapath_only 1000.000 -from $src -to $d
 set_min_delay 0 -from $src -to $d
 set output [get_pins [get_cells -of_objects $d]/Q]
 set_max_delay -datapath_only 1000.000 -from $src -to $output
 set ra [get_timing_paths -quiet -from $src -rise_through $q -rise_through $d -fall_to $output -delay_type max -max_paths 1]
 set rf [get_timing_paths -quiet -from $src -fall_through $q -fall_to $d -delay_type min -max_paths 1]
 if {![llength $ra] || ![llength $rf]} {puts "PULSE_MISSING $d max=[llength $ra] min=[llength $rf]";lappend failed $d;continue}
 set a [get_property DATAPATH_DELAY $ra]
 set f [get_property DATAPATH_DELAY $rf]
 # Conservative arithmetic across min/max PVT with a full 0.3 ns board jitter allowance.
 # DS181 CLB SR minimum is 1.04 ns for the Artix-7 -1.
 set width [expr {1000.000-0.300+$f-$a}]
 puts "PULSE $d threshold=1.04 width_lower=$width rise_max=$a fall_min=$f"
 if {$width<1.04} {lappend failed $d}
}
if {[llength $failed]} {error "Pulse width unqualified: $failed"}
puts "PASS pulse phase=0"
exit
