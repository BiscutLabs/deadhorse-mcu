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
2:  call measure
.globl f01_done
f01_done:
    nop
    wfi
    j f01_done

    /* Ibex dispatches fast cause 26 at base + 4*26. Fail closed elsewhere. */
    .section .text.vectors,"ax"
    .balign 256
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
