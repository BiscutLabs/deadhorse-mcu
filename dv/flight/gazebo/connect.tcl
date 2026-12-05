# All connections are outside the chip_core pad boundary. The numbered pin
# map is checked against the released board design on each graft.
set fixture gazebo_hil
create_cell -reference $fixtureTop -black_box $fixture
foreach name {clk up serialIn cs sclk mosi} {create_pin -direction IN $fixture/$name}
foreach name {actuator disabled} {create_pin -direction IN -from 8 -to 0 $fixture/$name}
foreach name {serialOut miso} {create_pin -direction OUT $fixture/$name}
if {[info exists gazeboEthernet] && $gazeboEthernet} {
    foreach name {ethernet_rx_valid ethernet_rx_bits_last ethernet_rxError ethernet_tx_ready} {
        create_pin -direction IN $fixture/$name
    }
    create_pin -direction IN -from 7 -to 0 $fixture/ethernet_rx_bits_data
    foreach name {ethernet_tx_valid ethernet_tx_bits_last} {create_pin -direction OUT $fixture/$name}
    create_pin -direction OUT -from 7 -to 0 $fixture/ethernet_tx_bits_data
}
if {$gazeboStream} {
    create_pin -direction IN -from 2 -to 0 $fixture/spiDisabled
    create_pin -direction IN $fixture/crsfSense
    create_pin -direction OUT $fixture/crsfTx
} else {create_pin -direction OUT $fixture/ready}
if {$gazeboReloadable} {
    foreach port {flashCs flashDisabled flashSclk flashMosi flashExternalMiso} {
        create_pin -direction IN $fixture/extraEvent_$port
    }
    foreach port {flashMiso holdReset} {create_pin -direction OUT $fixture/extraEvent_$port}
}
read_checkpoint -cell $fixture -strict gazebo-peer.dcp

proc attach_hil {source destination} {
    set net [one [get_nets -of_objects [one [get_pins $source]]]]
    connect_net -net $net -objects [one [get_pins $destination]]
}
proc hil_output {source destination name} {
    set sink [one [get_pins $destination]]
    disconnect_net -net [one [get_nets -of_objects $sink]] -objects $sink
    set net [create_net $name]
    connect_net -net $net -objects [list [one [get_pins $source]] $sink]
}
attach_hil raw_buf/O $fixture/clk
attach_hil board_up_reg/Q $fixture/up
if {$gazeboReloadable} {
    foreach {pad pin port} {
        23 I flashCs   23 T flashDisabled   18 I flashSclk
        19 I flashMosi 20 O flashExternalMiso
    } {
        attach_hil [format {pad[%d].io/%s} $pad $pin] $fixture/extraEvent_$port
    }
    set dq [one [get_pins {core/bidir_in[20]}]]
    if {[get_nets -of_objects $dq] ne [get_nets -of_objects [get_pins {pad[20].io/O}]]} {
        error "Unexpected QSPI DQ1 connection on the qualified base"
    }
    hil_output $fixture/extraEvent_flashMiso {core/bidir_in[20]} gazebo_flash_miso
    # Under the normal strapped POR mode the CPU push button is a warm reset.
    # BTNU drives the qualified 3000 mV brownout model and asserts cold POR.
    # Preserve both physical buttons and the entire downstream release path.
    set preset [one [get_pins {button[1].captured_reg/PRE}]]
    set buttonNet [one [get_nets -of_objects $preset]]
    set pinDriver [one [get_pins -leaf -of_objects [get_nets -segments -of_objects $preset] -filter {DIRECTION == OUT}]]
    if {[get_property REF_NAME $pinDriver] ne "IBUF"} {error "Unexpected routed BTNU driver: $pinDriver"}
    disconnect_net -net $buttonNet -objects $preset
    set combine [create_cell -reference LUT2 gazebo_cold_request]
    set_property INIT 4'he $combine
    connect_net -net $buttonNet -objects [get_pins $combine/I0]
    connect_net -net [create_net gazebo_loader_hold] -objects [list [get_pins $fixture/extraEvent_holdReset] [get_pins $combine/I1]]
    connect_net -net [create_net gazebo_combined_brownout] -objects [list [get_pins $combine/O] $preset]
}
# The physical FTDI RX pin's buffered input initially fed the SoC UART0.
# Disconnect that SoC receiver and hold it idle throughout a HIL session.
set rxpin [one [get_pins {core/input_in[6]}]]
set rxnet [one [get_nets -of_objects $rxpin]]
connect_net -net $rxnet -objects [one [get_pins $fixture/serialIn]]
disconnect_net -net $rxnet -objects $rxpin
create_cell -reference VCC gazebo_idle_high
set high [create_net gazebo_idle]
connect_net -net $high -objects [list [one [get_pins gazebo_idle_high/P]] $rxpin]
# J13 is dedicated to this external adapter. UART0 cannot drive the FTDI TX.
hil_output $fixture/serialOut {pad[9].io/I} gazebo_host_tx
set txDisable [one [get_pins {pad[9].io/T}]]
disconnect_net -net [one [get_nets -of_objects $txDisable]] -objects $txDisable
create_cell -reference GND gazebo_tx_enable
set low [create_net gazebo_drive_j13]
connect_net -net $low -objects [list [one [get_pins gazebo_tx_enable/G]] $txDisable]

# Sample the three outbound SPI lines where they enter the board output buffers.
# Input 9 is JB MISO. Pad 10 has no routed DRDY consumer on this chip
# profile. Firmware polls BMI270 STATUS over SPI for the next sample.
foreach {pad port} {12 sclk 13 mosi 14 cs} {
    attach_hil [format {pad[%d].io/I} $pad] $fixture/$port
}
hil_output $fixture/miso {core/input_in[9]} gazebo_imu_miso
if {$gazeboStream} {
    foreach {pad bit} {12 0 13 1 14 2} {
        attach_hil [format {pad[%d].io/T} $pad] [format {%s/spiDisabled[%d]} $fixture $bit]
    }
    hil_output $fixture/crsfTx {core/input_in[7]} gazebo_crsf_rx
    attach_hil {core/input_in[7]} $fixture/crsfSense
}
for {set i 0} {$i < 9} {incr i} {
    set index [expr {25+$i}]
    attach_hil [format {pad[%d].io/I} $index] [format {%s/actuator[%d]} $fixture $i]
    attach_hil [format {pad[%d].io/T} $index] [format {%s/disabled[%d]} $fixture $i]
}
set sync [get_cells -hier -filter {NAME =~ gazebo_hil/* && (NAME =~ *metastable_reg* || NAME =~ *stable_reg*) && REF_NAME =~ FD*}]
set expectedSync [expr {$gazeboStream ? 52 : 44}]
if {[llength $sync] != $expectedSync} {error "Expected $expectedSync synchronizer registers, found [llength $sync]"}
set_property ASYNC_REG TRUE $sync

set porCell [one [get_cells core/soc/por/released_reg]]
if {![get_property IS_LOC_FIXED $porCell] || ![get_property IS_BEL_FIXED $porCell]} {
    error "Lost qualified base POR placement during checkpoint insertion"
}
foreach pin {Q CLR} {
    set net [one [get_nets -of_objects [get_pins $porCell/$pin]]]
    if {![get_property IS_ROUTE_FIXED $net]} {error "Lost base POR $pin route during checkpoint insertion"}
}
if {$gazeboStream} {
    # Changing the UART1 launcher can change wake-domain CDC classification.
    # Record the topology before placement; release still uses the routed report.
    report_cdc -details -file gazebo-early-cdc.rpt
    set ramRules [get_drc_checks {REQP-1839 REQP-1840}]
    if {[llength $ramRules]!=2} {error "Missing asynchronous RAM control checks"}
    report_drc -checks $ramRules -file gazebo-early-ram-drc.rpt
    foreach violation [get_drc_violations -quiet] {
        if {[regexp {^(REQP-1839|REQP-1840)#} $violation]} {error "Unsafe fixture RAM control: $violation"}
    }
}
