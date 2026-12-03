.section .text,"ax"
.global _start
.option norvc
_start:
    li s0, 0x40012000
    li t0, 1
    sw t0, 0x200(s0)
    sw t0, 0x208(s0)
    li t0, 5
    sw t0, 4(s0)
    andi t0, a3, 64
    beqz t0, warm
    li t0, 1
    sw t0, 0(s0)
#ifdef PERF_WD
    li t1, 0x40000100
    li t0, 64
    sw t0, 0(t1)
    li t0, 0x57445354
    sw t0, 12(t1)
#endif
#ifdef BUTTON
    li s1, 0x40000400
    li t0, 64
    sw t0, 4(s1)
    sw t0, 40(s1)
    li t0, 4
    sw t0, 8(s1)
    li t0, 6
    sw t0, 12(s1)
    li t0, 0x15
    sw t0, 36(s1)
    li t0, 1
    sw t0, 28(s1)
    li t0, 0x200000
    csrw mie,t0
    csrci mstatus,8
    li t0, 1
    sw t0, 0(s1)
    wfi
    lw t0,24(s1)
    li t1,64
    bne t0,t1,failed
    li s1,0x40001000
    lw t0,8(s1)
    li t1,0x47
    bne t0,t1,failed
    j success
#endif
idle: wfi
    j idle
warm:
    andi t0,a3,EXPECTED_CAUSE
    beqz t0,failed
success:
    li t0,4
    sw t0,0(s0)
    j idle
failed:
    li t0,5
    sw t0,0(s0)
    j idle
