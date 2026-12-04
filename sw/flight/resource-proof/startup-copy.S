/* The S3 entry clears BSS. Restore writable initializers from the image
 * template before entering its unchanged main, as required on warm entry. */
.section .text.f01_copy,"ax"
.global __wrap_main
__wrap_main:
    la t0, __data_load
    la t1, __data_begin
    la t2, __data_end
1:
    bgeu t1, t2, 2f
    lbu t3, 0(t0)
    sb t3, 0(t1)
    addi t0, t0, 1
    addi t1, t1, 1
    j 1b
2:
    tail __real_main
