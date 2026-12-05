# Audit the physical PHY interface on the routed checkpoint.
proc eth_one {objects} {
    if {[llength $objects] != 1} {error "expected one RGMII object, found $objects"}
    return [lindex $objects 0]
}
proc eth_peer {pin direction reference refpin} {
    set nets [get_nets -segments -of_objects $pin]
    set matched [get_pins -leaf -of_objects $nets -filter "DIRECTION == $direction && REF_NAME == $reference && REF_PIN_NAME == $refpin"]
    set cell [eth_one [get_cells -of_objects [eth_one $matched]]]
    if {![string match gazebo_ethernet/* $cell] || [get_property LOC $cell] eq ""} {
        error "unexpected RGMII cell $cell"
    }
    return $cell
}
# Verify MDIO pins and buffers belong strictly to gazebo_ethernet.
# Vivado transforms IOBUF into leaf IBUF + OBUFT primitives in routed checkpoints.
foreach {name package pairs} {
    rgmii_mdc  AA16 {{OUT OBUF O}}
    rgmii_mdio Y16  {{IN IBUF I} {OUT OBUFT O}}
} {
    set port [eth_one [get_ports $name]]
    if {[get_property PACKAGE_PIN $port] ne $package} {error "incorrect package pin for $name"}
    foreach spec $pairs {
        lassign $spec dir ref pin
        eth_peer $port $dir $ref $pin
    }
}
# Verify TXC ODDR shares the exact same BUFG clock net as the TX data/control ODDRs.
set txClkBuf [eth_peer [eth_one [get_ports rgmii_clocks_tx]] OUT OBUF O]
set txClkDdr [eth_peer [get_pins $txClkBuf/I] OUT ODDR Q]
set txClkNet [eth_one [get_nets -segments -of_objects [get_pins $txClkDdr/C]]]

set io_report [open ethernet-io.tsv w]
puts $io_report "port\tball\tpad\tddr\tsetup_ns\thold_ns"
foreach {dir name package} {
    rx rgmii_rx_ctl W10 rx {rgmii_rx_data[0]} AB16 rx {rgmii_rx_data[1]} AA15
    rx {rgmii_rx_data[2]} AB15 rx {rgmii_rx_data[3]} AB11
    tx rgmii_tx_ctl V10 tx {rgmii_tx_data[0]} Y12 tx {rgmii_tx_data[1]} W12
    tx {rgmii_tx_data[2]} W11 tx {rgmii_tx_data[3]} Y11
} {
    set port [eth_one [get_ports $name]]
    if {[get_property PACKAGE_PIN $port] ne $package} {error "incorrect package pin for $name"}
    if {$dir eq "rx"} {
        set pad [eth_peer $port IN IBUF I]
        set delay [eth_peer [get_pins $pad/O] IN IDELAYE2 IDATAIN]
        set ddr [eth_peer [get_pins $delay/DATAOUT] IN IDDR D]
        if {[get_property DDR_CLK_EDGE $ddr] ne "SAME_EDGE_PIPELINED"} {error "RX nibble capture on $name"}
        set io_clk [eth_peer [get_pins $ddr/C] OUT BUFIO O]
        set path_args [list -from $port -to [get_pins $ddr/D]]
    } else {
        set pad [eth_peer $port OUT OBUF O]
        set ddr [eth_peer [get_pins $pad/I] OUT ODDR Q]
        if {[eth_one [get_nets -segments -of_objects [get_pins $ddr/C]]] ne $txClkNet} {
            error "TX ODDR $ddr does not share the forwarded TXC BUFG clock"
        }
        set path_args [list -from [get_pins $ddr/C] -to $port]
    }
    set setup [eth_one [get_timing_paths -delay_type max {*}$path_args]]
    set hold [eth_one [get_timing_paths -delay_type min {*}$path_args]]
    set max_slack [get_property SLACK $setup]
    set min_slack [get_property SLACK $hold]
    puts $io_report [join [list $name $package $pad $ddr $max_slack $min_slack] "\t"]
    if {![string is double -strict $max_slack] || ![string is double -strict $min_slack]
            || $max_slack < 0 || $min_slack < 0} {error "RGMII timing failure on $name ($max_slack, $min_slack)"}
    if {$dir eq "tx"} {
        # With TXDLY=1 (edge-aligned TXC), verify data-to-clock skew stays within +/-0.70 ns at FPGA pins.
        set max_lag  [expr {0.70 - $max_slack}]
        set min_lag  [expr {$min_slack - 0.70}]
        puts $io_report "# $name edge-aligned data-to-TXC skew (ns): $min_lag..$max_lag"
        if {$max_lag > 0.700001 || $min_lag < -0.700001} {
            error "PHY TX skew exceeded on $name: $min_lag..$max_lag ns"
        }
    }
}
close $io_report
report_datasheet -file ethernet-datasheet.rpt
