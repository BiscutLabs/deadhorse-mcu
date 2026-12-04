# Verify the external fixture connections on the immutable routed checkpoint.
if {$argc ni {1 2} || ($argc==2 && [lindex $argv 1] ni {--stream --reloadable})} {error "Expected the 32 KiB bench checkpoint and optional profile"}
set reloadable [expr {[lindex $argv 1] eq "--reloadable"}]
open_checkpoint [file normalize [lindex $argv 0]]
if {![report_route_status -boolean_check ROUTED_FULLY]} {error "Unrouted external HIL image"}
set trace [open gazebo-pin-map.tsv w]
puts $trace "driver\treceiver"
set porCell [get_cells core/soc/por/released_reg]
if {[llength $porCell]!=1 || ![get_property IS_LOC_FIXED $porCell] || ![get_property IS_BEL_FIXED $porCell]} {
    error "Routed image lost the qualified base POR placement"
}
foreach pin {Q CLR} {
    set net [get_nets -of_objects [get_pins $porCell/$pin]]
    if {[llength $net]!=1 || ![get_property IS_ROUTE_FIXED $net]} {error "Routed image lost the base POR $pin route"}
}
puts $trace "$porCell\t[get_property LOC $porCell]/[get_property BEL $porCell]"
proc match_net {a b} {
    global trace
    set p [get_pins $a]
    set q [get_pins $b]
    if {[llength $p]!=1 || [llength $q]!=1} {error "Missing physical pins $a or $b"}
    set segs [get_nets -segments -of_objects $p]
    set other [get_nets -segments -of_objects $q]
    if {![llength $segs] || ![llength $other]} {error "Missing physical net for $a or $b"}
    set found 0
    foreach net $other {
        if {[lsearch -exact $segs $net]>=0} {set found 1}
    }
    if {!$found} {error "Routed fixture wiring mismatch at $a and $b"}
    puts $trace "$a\t$b"
}
foreach {i sn} {12 sclk 13 mosi 14 cs} {
    match_net [format {pad[%d].io/I} $i] gazebo_hil/$sn
}
match_net gazebo_hil/miso {core/input_in[9]}
if {$argc==2} {
    match_net gazebo_hil/crsfTx {core/input_in[7]}
    match_net {core/input_in[7]} gazebo_hil/crsfSense
    match_net board_up_reg/Q gazebo_hil/supply/metastable_reg/D
    match_net gazebo_hil/supply/metastable_reg/Q gazebo_hil/supply/stable_reg/D
    foreach stage {metastable_reg stable_reg} {
        set reg [get_cells gazebo_hil/supply/$stage]
        if {[llength $reg]!=1 || ![get_property ASYNC_REG $reg]} {
            error "Missing synchronized fixture power-up stage $stage"
        }
    }
    foreach {pad bit} {12 0 13 1 14 2} {
        match_net [format {pad[%d].io/T} $pad] [format {gazebo_hil/spiDisabled[%d]} $bit]
    }
}
if {$reloadable} {
    foreach {pad pin port package} {
        23 I flashCs AB22    23 T flashDisabled AB22   18 I flashSclk AB18
        19 I flashMosi AB21  20 O flashExternalMiso AB20
    } {
        if {[get_property PACKAGE_PIN [get_ports [format {pads[%d]} $pad]]] ne $package} {
            error "Wrong QSPI package pin for $port"
        }
        match_net [format {pad[%d].io/%s} $pad $pin] gazebo_hil/extraEvent_$port
    }
    match_net gazebo_hil/extraEvent_flashMiso {core/bidir_in[20]}
    set combine [get_cells gazebo_cold_request]
    if {[llength $combine]!=1 || [get_property REF_NAME $combine] ne "LUT2" ||
        [string tolower [get_property INIT $combine]] ne "4'he"} {error "Wrong loader cold request logic"}
    set button [get_ports brownout_button]
    if {[get_property PACKAGE_PIN $button] ne "F15"} {error "Incorrect physical brownout button"}
    set buffer [get_cells -of_objects [get_pins -leaf -of_objects [get_nets -of_objects $button] \
        -filter {REF_NAME == IBUF && REF_PIN_NAME == I}]]
    if {[llength $buffer]!=1} {error "Missing physical brownout input buffer"}
    match_net $buffer/O $combine/I0
    match_net gazebo_hil/extraEvent_holdReset $combine/I1
    match_net $combine/O {button[1].captured_reg/PRE}
    match_net {button[1].captured_reg/Q} {button[1].meta_reg/D}
    match_net {button[1].meta_reg/Q} {button[1].stable_reg/D}
    set hold [get_pins -leaf -of_objects [get_nets -segments -of_objects [get_pins $combine/I1]] -filter {DIRECTION == OUT}]
    if {[llength $hold]!=1 || $hold ne "gazebo_hil/extraEvent_imageLoader/held_reg/Q" ||
        [get_property REF_NAME $hold] ni {FDRE FDSE}} {error "Unregistered or unrecognized loader hold: $hold"}
    match_net raw_buf/O gazebo_hil/extraEvent_imageLoader/held_reg/C
    puts $trace "$hold\t$combine/I1"
    set rams [get_cells -hier -filter {NAME =~ gazebo_hil/extraEvent_imageNor/* && REF_NAME =~ RAMB*}]
    set bytes 0
    foreach ram $rams {
        set kind [get_property REF_NAME $ram]
        if {$kind ni {RAMB18E1 RAMB36E1}} {error "Unexpected flash RAM primitive $ram"}
        incr bytes [expr {$kind eq "RAMB36E1" ? 4096 : 2048}]
        foreach p {CLKARDCLK CLKBWRCLK} {match_net raw_buf/O $ram/$p}
        # Vivado programs both primitive width fields on a true dual-port
        # macro even when the serial read port's physical write enables are tied low.
        set writers {}
        foreach bus {WEA WEBWE} {
            set enables [get_pins -of_objects $ram -filter "REF_PIN_NAME =~ ${bus}*"]
            if {![llength $enables]} {error "Missing flash write enables: $ram/$bus"}
            foreach enable $enables {
                set src [get_pins -leaf -of_objects [get_nets -segments -of_objects $enable] -filter {DIRECTION == OUT}]
                if {[llength $src]!=1 || [get_property REF_NAME $src] eq "VCC"} {
                    error "Unknown or always-enabled flash writer: $enable"
                }
                if {[get_property REF_NAME $src] ne "GND"} {lappend writers $bus}
            }
        }
        set writers [lsort -unique $writers]
        if {[llength $writers]!=1} {error "Expected one writable port on the external flash RAM $ram, found $writers"}
        set initCount 0
        foreach prop [list_property $ram] {
            if {![regexp {^INITP?_[0-9A-F]{2}$} $prop]} {continue}
            incr initCount
            if {![regexp -nocase {^256'h0+$} [get_property $prop $ram]]} {
                error "Nonempty application flash initialization: $ram/$prop"
            }
        }
        set expected [expr {$kind eq "RAMB36E1" ? 144 : 72}]
        if {$initCount!=$expected} {error "Incomplete flash initialization inventory for $ram"}
        puts $trace "$ram\t$kind/writer=$writers/empty_init_properties=$initCount"
    }
    if {$bytes!=65536} {error "Unexpected reloadable block RAM usable bytes $bytes"}
    puts "PASS external reloadable flash and two-source cold request at the physical brownout button"
}
match_net gazebo_hil/serialOut {pad[9].io/I}
match_net raw_buf/O gazebo_hil/clk
match_net board_up_reg/Q gazebo_hil/up
foreach {port package} {
    {inputs[6]} V18 {pads[9]} AA19
    {pads[12]} W7 {pads[13]} V8 {pads[14]} V9
    {pads[25]} M16 {pads[26]} H20 {pads[27]} G20 {pads[28]} K21 {pads[29]} K22
    {pads[30]} L14 {pads[31]} L15 {pads[32]} L19 {pads[33]} L20
} {
    set p [get_ports $port]
    if {[llength $p]!=1 || [get_property PACKAGE_PIN $p] ne $package ||
        [get_property IOSTANDARD $p] ne "LVCMOS33"} {error "Wrong Nexys package assignment for $port"}
    puts $trace "$port\t$package"
}
set serial [get_ports {inputs[6]}]
set net [get_nets -of_objects $serial]
set ibn [get_cells -of_objects [get_pins -leaf -of_objects $net -filter {REF_NAME == IBUF && REF_PIN_NAME == I}]]
if {[llength $ibn]!=1} {error "J13 RX buffer missing"}
match_net [lindex $ibn 0]/O gazebo_hil/serialIn
foreach {pin ref} {{{core/input_in[6]}} VCC {{pad[9].io/T}} GND} {
    set target [get_pins [lindex $pin 0]]
    set drivers [get_pins -leaf -of_objects [get_nets -segments -of_objects $target] -filter {DIRECTION == OUT}]
    if {![llength $drivers]} {error "Undriven J13 isolation at $target"}
    foreach driver $drivers {
        if {[get_property REF_NAME $driver] ne $ref} {error "Wrong J13 isolation at $target: $driver"}
    }
    puts $trace "$drivers\t$target"
}
for {set i 0} {$i<9} {incr i} {
    set pad [expr {25+$i}]
    match_net [format {pad[%d].io/I} $pad] [format {gazebo_hil/actuator[%d]} $i]
    match_net [format {pad[%d].io/T} $pad] [format {gazebo_hil/disabled[%d]} $i]
}
close $trace
puts "PASS external SPI, J13 and nine actuator data/enable pairs at routed board boundary"
