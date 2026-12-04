.section .text.start,"ax"
.globl _start
_start:
    csrci mstatus, 8
    .option push
    .option norelax
    la sp, __stack_top
    .option pop
    la t0, trap_entry
    csrw mtvec, t0
    la t0, __bss_start
    la t1, __bss_end
1:  bgeu t0, t1, 2f
    sw zero, 0(t0)
    addi t0, t0, 4
    j 1b
2:  call hil_run
    j hil_stop

/* The Ibex vector base is aligned to 256 bytes. Synchronous traps land
 * at offset zero; interrupt enables remain clear in this stepped image. */
.section .text.trap,"ax"
.balign 256
trap_entry:
#ifdef GAZEBO_REALTIME
    .option push
    .option norvc
    .rept 29
    j hil_stop
    .endr
    j rt_timer_irq
    j hil_stop
    j hil_stop
    .option pop
#else
    j hil_stop
#endif
