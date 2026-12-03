.section .text,"ax"
.global _start
.option norvc
_start:
#ifdef BUTTON
    li s0,0x40020100
    li t0,16
    sw t0,16(s0)
    li t0,2048
    csrw mie,t0
    csrci mstatus,8
poll:
    lw t0,12(s0)
    andi t0,t0,16
    bnez t0,send
    wfi
    j poll
send:
    li t0,16
    sw t0,20(s0)
    li s0,0x40001000
ready:
    lw t0,12(s0)
    andi t0,t0,1
    beqz t0,ready
    li t0,0x47
    sw t0,0(s0)
    li t0,1
    sw t0,4(s0)
#endif
#ifdef LITE_WD
    li s0,0x40000200
    lw t0,20(s0)
    andi t0,t0,8
    bnez t0,idle
    li t0,256
    sw t0,0(s0)
    li t0,0x57445354
    sw t0,12(s0)
#endif
idle:
    wfi
    j idle
