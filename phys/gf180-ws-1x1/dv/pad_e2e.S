/* Normal ROM entry. GPIO0 is the input and GPIO2 is the echo output. */
.section .text
.global _start
_start:
    li t0, GPIO_BASE
    li t1, 1
    sw t1, 0x208(t0)   /* Route pin 2 from GPIO. */
    li t2, 4
    sw t2, 4(t0)       /* Only GPIO2 drives. GPIO1 is the boot strap. */
    li t2, USB_BASE
    sw t1, 0(t2)       /* Connect the real full-speed peripheral. */
1:  lw t2, 8(t0)
    andi t2, t2, 1
    slli t2, t2, 2
    sw t2, 0(t0)
    j 1b
