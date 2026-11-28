proc verify_reg {name value} {
    set actual [dict get [get_reg -force [list $name]] $name]
    if {$actual != $value} {error "register $name: expected $value, got $actual"}
}
source dv/soc/debug/pins.tcl
targets deadhorse.perf
halt
set_reg {fp 0x24681357 pc 0x20000000}
verify_reg fp 0x24681357
targets deadhorse.lite
halt
set_reg {fp 0x13572468 pc 0x30000000}
verify_reg fp 0x13572468

# Keep the same TAP and active debug module across warm reset. Select a marker
# different from the cold value observed at this exact DMI address. Both possible
# markers encode ADDI x0,x0,imm and have no architectural effect if executed.
set progbuf7 0x27
set initial [riscv dmi_read $progbuf7]
set marker [expr {$initial == 0x07d00013 ? 0x07e00013 : 0x07d00013}]
riscv dmi_write $progbuf7 $marker
if {[riscv dmi_read $progbuf7] != $marker} {error "debug marker was not written"}
pins warm-reset-stopped
targets deadhorse.perf
wait_halt 5000
if {[riscv dmi_read $progbuf7] != $marker} {error "warm reset cleared debug module state"}
verify_reg pc 0x80
riscv set_mem_access progbuf
set status [lindex [read_memory 0x40000300 32 1] 0]
if {$status != 9} {error "warm reset must hold lite and report a fresh warm epoch: $status"}
mww 0x40000304 0x50455246
targets deadhorse.lite
wait_halt 5000
verify_reg pc 0x30000000
set_reg {fp 0x13572468}
verify_reg fp 0x13572468
targets deadhorse.perf
set_reg {fp 0x11223344}
verify_reg fp 0x11223344
targets deadhorse.lite
verify_reg fp 0x13572468
echo "PASS T32 INDEPENDENT RESET"
shutdown
