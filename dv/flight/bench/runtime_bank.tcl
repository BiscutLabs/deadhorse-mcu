# Add the data bank alongside the main-memory instance. The firmware and SoC
# use the existing registered grant and terminal reply for unmapped CPU data.
set d core/soc/digital
set mem $d/memory
set ram $d/flight_runtime_ram
create_cell -reference BenchRuntimeRam -black_box $ram
foreach pin {clk req grant write fabricError} {create_pin -direction IN $ram/$pin}
foreach {pin high} {word 29 wdata 31 lanes 3 fabricData 31} {
    create_pin -direction IN -from $high -to 0 $ram/$pin
}
create_pin -direction OUT $ram/error
create_pin -direction OUT -from 31 -to 0 $ram/data
read_checkpoint -cell $ram -strict runtime-ram.dcp
proc tap {source sink} {
    set net [one [get_nets -of_objects [one [get_pins $source]]]]
    connect_net -net $net -objects [one [get_pins $sink]]
}
proc replace_input {old sink source newNet} {
    tap $old $sink
    set pin [one [get_pins $old]]
    disconnect_net -net [one [get_nets -of_objects $pin]] -objects $pin
    set net [create_net $newNet]
    connect_net -net $net -objects [list $pin [one [get_pins $source]]]
}
foreach {soc fixture} {clk clk peripheral_req req peripheral_gnt grant peripheral_bits_we write} {
    tap $mem/$soc $ram/$fixture
}
for {set i 0} {$i < 32} {incr i} {
    tap [format {%s/peripheral_bits_wdata[%d]} $mem $i] [format {%s/wdata[%d]} $ram $i]
    if {$i >= 2} {
        tap [format {%s/peripheral_bits_addr[%d]} $mem $i] [format {%s/word[%d]} $ram [expr {$i-2}]]
    }
    if {$i < 4} {tap [format {%s/peripheral_bits_be[%d]} $mem $i] [format {%s/lanes[%d]} $ram $i]}
    replace_input [format {%s/peripheral_rdata[%d]} $mem $i] [format {%s/fabricData[%d]} $ram $i] \
        [format {%s/data[%d]} $ram $i] $d/flight_runtime_data_$i
}
replace_input $mem/peripheral_err $ram/fabricError $ram/error $d/flight_runtime_error
