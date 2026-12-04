.section .text.start,"ax"
.globl _start
_start:
    csrci mstatus, 8
    .option push
    .option norelax
    la sp, __stack_top
    .option pop
    li t0, 0x2000
    csrs mstatus, t0
    la t0, __bss_start
    la t1, __bss_end
1:  bgeu t0, t1, 2f
    sw zero, 0(t0)
    addi t0, t0, 4
    j 1b
2:
#ifdef INTEGRATED_STARTUP
    la t0, __data_load
    la t1, __data_begin
    la t2, __data_end
3:  bgeu t1, t2, 4f
    lbu t3, 0(t0)
    sb t3, 0(t1)
    addi t0, t0, 1
    addi t1, t1, 1
    j 3b
4:
#endif
    call measure
.globl f01_done
f01_done:
    nop
    wfi
    j f01_done

    /* Ibex dispatches fast cause 26 at base + 4*26. Fail closed elsewhere. */
#ifdef INTEGRATED_STARTUP
    /* Aligned by the linker after the startup and ring-drain code. */
    .section .text.integrated_vectors,"ax"
#else
    .section .text.vectors,"ax"
    .balign 256
#endif
    .globl vectors
vectors:
    .option push
    .option norvc
    .rept 26
    j f01_fault
    .endr
    j timer_irq
    .rept 5
    j f01_fault
    .endr
    .option pop
