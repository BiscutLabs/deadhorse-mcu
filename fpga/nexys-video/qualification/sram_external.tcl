set_param general.maxThreads 3
open_checkpoint [lindex $argv 0]
reset_timing
config_timing_analysis -enable_preset_clear_arcs true
create_clock -name board100 -period 10 [get_ports sysclk]
create_generated_clock -name por -source [get_pins por_level_reg/C] -edges {47 95 143} [get_pins por_buf/O]
foreach {idx name assertion release} {0 cpu_reset_n fall rise 1 brownout_button rise fall} {
 set src [get_ports $name]
 set_input_delay -clock board100 -min 0 $src
 set_input_delay -clock board100 -max 0 $src
 set cell [get_cells [format {button[%d].captured_reg} $idx]]
 set pres [get_pins $cell/PRE]
 set q [get_pins $cell/Q]
 if {[llength $pres]!=1} {error "Missing asynchronous assertion $name"}
 set_max_delay -datapath_only 1000 -from $src -to $q
 set_min_delay 0 -from $src -to $pres
 set a [get_timing_paths -quiet -${assertion}_from $src -rise_through $pres -rise_to $q -delay_type max -max_paths 1]
 set r [get_timing_paths -quiet -${release}_from $src -fall_to $pres -delay_type min -max_paths 1]
 if {![llength $a] || ![llength $r]} {error "Missing assertion/release arc for $name"}
 set tA [get_property DATAPATH_DELAY $a]
 set tR [get_property DATAPATH_DELAY $r]
 set minimum [expr {1.040+$tA-$tR}]
 # The package regression in dv/soc/fpga/peer.cpp drives one complete tick,
 # whose shorter length is 10,416 ps. Bind that already-tested socket pulse
 # to the actual CLB preset aperture; Pad->Q includes extra pessimism here.
 if {$minimum>10.416} {error "Routed $name sufficient pulse $minimum ns exceeds the 10.416 ns package regression"}
 puts "PACKAGE_PULSE $name sufficient_package_ns=$minimum source_to_captured_Q_max=$tA source_to_PRE_deassert_min=$tR"
}
puts "PASS external phase=0"
exit
