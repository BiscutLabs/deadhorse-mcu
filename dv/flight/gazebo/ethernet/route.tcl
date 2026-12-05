# Overlay two external cells on the qualified 32 KiB FPGA base.
# Run in the build directory containing network.dcp and gazebo-peer.dcp.
if {$argc != 3} {error "expected base, Ethernet endpoint, and verified UART placement guide"}
set here [file dirname [file normalize [info script]]]
proc one {objects} {
    if {[llength $objects] != 1} {error "expected one object, got $objects"}
    return [lindex $objects 0]
}
open_checkpoint [file normalize [lindex $argv 0]]
set fixtureTop ReloadableStreamBench
set gazeboStream 1
set gazeboReloadable 1
set gazeboEthernet 1
set por [one [get_cells core/soc/por/released_reg]]
set_property IS_LOC_FIXED true $por
set_property IS_BEL_FIXED true $por
foreach pin {Q CLR} {
    set net [one [get_nets -of_objects [get_pins $por/$pin]]]
    set_property IS_ROUTE_FIXED true $net
}
write_verilog -mode funcsim -cell core core-before.v
source [file join $here ../connect.tcl]
set eth gazebo_ethernet
create_cell -reference GazeboEthernet -black_box $eth
foreach {dir scalars vectors} {
    IN    {clk up rgmii_clocks_rx rgmii_rx_ctl stream_tx_valid stream_tx_last} {{rgmii_rx_data 4} {stream_tx_data 8}}
    OUT   {rgmii_clocks_tx rgmii_tx_ctl rgmii_rst_n mdio_mdc stream_rx_valid stream_rx_last stream_rx_error stream_tx_ready} {{rgmii_tx_data 4} {stream_rx_data 8}}
    INOUT {mdio_mdio} {}
} {
    foreach name $scalars {create_pin -direction $dir $eth/$name}
    foreach vector $vectors {
        lassign $vector name width
        create_pin -direction $dir -from [expr {$width-1}] -to 0 $eth/$name
    }
}
read_checkpoint -cell $eth -strict [file normalize [lindex $argv 1]]
attach_hil raw_buf/O $eth/clk
attach_hil board_up_reg/Q $eth/up
proc bench_wire {name a b} {
    connect_net -net [create_net $name] -objects [list [one [get_pins $a]] [one [get_pins $b]]]
}
foreach {a b width} {
    rx_valid rx_valid 1   rx_bits_last rx_last 1   rxError rx_error 1
    tx_valid tx_valid 1   tx_bits_last tx_last 1   tx_ready tx_ready 1
    rx_bits_data rx_data 8   tx_bits_data tx_data 8
} {
    for {set i 0} {$i<$width} {incr i} {
        set suffix [expr {$width==1 ? "" : [format {[%d]} $i]}]
        bench_wire eth_${b}_$i gazebo_hil/ethernet_${a}$suffix $eth/stream_${b}$suffix
        set segments [get_nets -segments -of_objects [get_pins $eth/stream_${b}$suffix]]
        if {[llength [get_pins -quiet -leaf -of_objects $segments -filter {NAME =~ core/*}]]} {
            error "Ethernet stream pin connected to chip_core: $b$suffix"
        }
    }
}
# RGMII and MDIO package assignments follow the Digilent Nexys Video Rev A master XDC.
foreach {name pin_name dir package} {
    rgmii_clocks_rx rgmii_clocks_rx IN    V13
    rgmii_rx_ctl    rgmii_rx_ctl    IN    W10
    rgmii_rx_data   rgmii_rx_data   IN    {AB16 AA15 AB15 AB11}
    rgmii_clocks_tx rgmii_clocks_tx OUT   AA14
    rgmii_tx_ctl    rgmii_tx_ctl    OUT   V10
    rgmii_tx_data   rgmii_tx_data   OUT   {Y12 W12 W11 Y11}
    rgmii_rst_n     rgmii_rst_n     OUT   U7
    rgmii_mdc       mdio_mdc        OUT   AA16
    rgmii_mdio      mdio_mdio       INOUT Y16
} {
    if {[llength $package]==1} {create_port -direction $dir $name} else {
        create_port -direction $dir -from 3 -to 0 $name
    }
    set index 0
    foreach ball $package {
        set bit [expr {[llength $package]==1 ? $name : [format {%s[%d]} $name $index]}]
        set cell_bit [expr {[llength $package]==1 ? $pin_name : [format {%s[%d]} $pin_name $index]}]
        set port [one [get_ports $bit]]
        set peer [one [get_pins $eth/$cell_bit]]
        if {$name eq "rgmii_rst_n"} {
            create_cell -reference OBUF ethernet_reset_pad
            bench_wire ethernet_reset_drive $eth/$cell_bit ethernet_reset_pad/I
            set peer [one [get_pins ethernet_reset_pad/O]]
        }
        connect_net -net [create_net io_${name}_$index] -objects [list $peer $port]
        set_property PACKAGE_PIN $ball $port
        set_property IOSTANDARD [expr {$name eq "rgmii_rst_n" ? "LVCMOS33" : "LVCMOS25"}] $port
        if {$dir eq "OUT" && $name ni {rgmii_rst_n rgmii_mdc}} {set_property SLEW FAST $port}
        if {$name eq "rgmii_mdio"} {set_property PULLTYPE PULLUP $port}
        incr index
    }
}
# Group the Ethernet IDELAYCTRL and all five RX IDELAYE2 cells explicitly.
set idelay_cells [get_cells -hier -filter {NAME =~ gazebo_ethernet/* && (REF_NAME == IDELAYCTRL || REF_NAME == IDELAYE2)}]
if {[llength $idelay_cells] != 6} {error "expected 1 IDELAYCTRL + 5 IDELAYE2 cells, got [llength $idelay_cells]"}
set_property IODELAY_GROUP bench_eth_idelay_grp $idelay_cells
# Keep rgmii_pll in Bank 13's dedicated CMT so IBUF->PLLE2_ADV uses the direct clock backbone.
set rgmii_pll [one [get_cells -hier -filter {NAME =~ gazebo_ethernet/*rgmii_pll* && REF_NAME =~ PLLE2_*}]]
set rx_cmt_pll [one [get_sites -filter {SITE_TYPE == PLLE2_ADV} -of_objects [get_clock_regions -of_objects [get_sites -of_objects [get_package_pins V13]]]]]
set_property LOC $rx_cmt_pll $rgmii_pll

create_clock -name bench_eth_rx -period 8.000 [get_ports rgmii_clocks_rx]
set txBuf [one [get_cells -of_objects [get_pins -leaf -of_objects [get_nets -segments -of_objects [get_ports rgmii_clocks_tx]] -filter {REF_NAME == OBUF && REF_PIN_NAME == O}]]]
set txDdr [one [get_cells -of_objects [get_pins -leaf -of_objects [get_nets -segments -of_objects [get_pins $txBuf/I]] -filter {REF_NAME == ODDR && REF_PIN_NAME == Q}]]]
create_generated_clock -name bench_eth_tx -source [get_pins $txDdr/C] -divide_by 1 [get_ports rgmii_clocks_tx]
# TXC is itself an ODDR output. Bound clock-to-pad propagation by one DDR
# interval. The data/control checks below independently use that forwarded clock.
set_max_delay -datapath_only 4.00 -from [get_pins $txDdr/C] -to [get_ports rgmii_clocks_tx]
# RTL8211E RGMII-ID (RXDLY=1, TXDLY=1 via MDIO Extension Page 0xa4 Reg 0x1c; RGMII v2.0):
# - RX (PHY TX -> FPGA RX): PHY delays RXC ~2.0 ns (center-aligned), TsetupT >= 1.2 ns, TholdT >= 1.2 ns.
#   Subtracting 0.10 ns board skew requires 1.10 ns setup and 1.10 ns hold at FPGA pins.
# - TX (FPGA TX -> PHY RX): PHY delays TXC ~2.0 ns internally, requiring TsetupR >= 1.0 ns, TholdR >= 1.0 ns
#   (we enforce tighter +/-0.70 ns edge-aligned skew at FPGA pins, guaranteeing >= 1.20 ns at PHY with 0.10 ns board skew).
foreach edge {rising falling} {
    set args [expr {$edge eq "rising" ? {} : {-clock_fall -add_delay}}]
    set_input_delay  -clock bench_eth_rx -max 2.90 {*}$args [get_ports {rgmii_rx_data[*] rgmii_rx_ctl}]
    set_input_delay  -clock bench_eth_rx -min 1.10 {*}$args [get_ports {rgmii_rx_data[*] rgmii_rx_ctl}]
    set_output_delay -clock bench_eth_tx -max 3.30 {*}$args [get_ports {rgmii_tx_data[*] rgmii_tx_ctl}]
    set_output_delay -clock bench_eth_tx -min 0.70 {*}$args [get_ports {rgmii_tx_data[*] rgmii_tx_ctl}]
}
# Reset and 1.5 MHz MDIO are asynchronous / slow management lines in the 48 MHz domain.
set_false_path -to [get_ports {rgmii_rst_n rgmii_mdc rgmii_mdio}]
set_output_delay -clock mmcm48 -max 5.0 [get_ports {rgmii_rst_n rgmii_mdc rgmii_mdio}]
set_output_delay -clock mmcm48 -min -2.0 [get_ports {rgmii_rst_n rgmii_mdc rgmii_mdio}]
set_false_path -from [get_ports rgmii_mdio]
set_input_delay -clock mmcm48 -max 5.0 [get_ports rgmii_mdio]
set_input_delay -clock mmcm48 -min 0.0 [get_ports rgmii_mdio]
source [file join $here cdc.tcl]
source [file join $here floorplan.tcl]
write_checkpoint ethernet-preplace.dcp
# This overlay adds two independently synthesized blocks. Reusing the
# normal small-ECO placer stranded Ethernet LUTs despite free slices in
# the PHY region. Let Vivado place the full FPGA copy with its protected
# POR placement and fixed release routes, then requalify the entire result.
route_design -unroute
place_design -unplace
set protected [get_cells -hier -filter {NAME =~ core/* && IS_PRIMITIVE && REF_NAME != GND && REF_NAME != VCC}]
read_checkpoint -incremental [file normalize [lindex $argv 2]] -fix_objects $protected
report_incremental_reuse -file ethernet-reuse.rpt
set por [one [get_cells core/soc/por/released_reg]]
if {![get_property IS_LOC_FIXED $por] || ![get_property IS_BEL_FIXED $por]} {error "lost protected POR placement"}
foreach pin {Q CLR} {
    if {![get_property IS_ROUTE_FIXED [one [get_nets -of_objects [get_pins $por/$pin]]]]} {
        error "lost protected POR route $pin"
    }
}
place_design
route_design -preserve
report_route_status -file ethernet-route.rpt
if {![report_route_status -boolean_check ROUTED_FULLY]} {error "incomplete bench route"}
write_checkpoint ethernet-routed.dcp
write_verilog -mode funcsim -cell core core-after.v
puts [exec python -B [file join $here boundary.py] core-before.v core-after.v]
report_timing_summary -report_unconstrained -file ethernet-timing.rpt
report_cdc -details -file ethernet-cdc.rpt
report_bus_skew -file ethernet-bus-skew.rpt
report_drc -file ethernet-drc.rpt
