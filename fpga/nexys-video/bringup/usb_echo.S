/* Production-ROM application. No stack, traps, interrupts or debug transport. */
.section .text
.global _start
_start:
    li s0, GPIO_BASE
    li s1, USB_BASE
    li s2, UART_BASE
    li t0, 1
    sw t0, 0x208(s0)
    li t1, 4
    sw t1, 4(s0)
    sw t0, 0(s1)             /* Attach native full-speed USB. */
    sw zero, 0(s2)
    sw t0, 8(s2)
    li t1, 12
    sw t1, 8(s2)
    li t1, 944
    sw t1, 4(s2)
    li t1, 3
    sw t1, 0(s2)
    sw t0, 8(s2)
    la s3, banner
print:
    lbu t1, 0(s3)
    beqz t1, poll
tx_ready:
    lw t2, 0x14(s2)
    andi t2, t2, 1
    beqz t2, tx_ready
    sw t1, 0x0c(s2)
    addi s3, s3, 1
    j print
poll:
    lw t1, 8(s0)
    andi t1, t1, 1
    slli t1, t1, 2
    sw t1, 0(s0)
    lw t1, 0x10(s1)
    andi t1, t1, 7           /* Configured, RX byte available, TX space. */
    li t2, 7
    bne t1, t2, poll
    lw t1, 0x0c(s1)
    sw t1, 4(s1)
    li t2, 1
    sw t2, 8(s1)             /* Pop exactly the RX byte just echoed. */
    j poll
banner:
    .asciz "Deadhorse native USB echo\r\n"
