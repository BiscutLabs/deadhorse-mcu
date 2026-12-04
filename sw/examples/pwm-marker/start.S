.section .text.start,"ax",@progbits
.global _start
_start:
    li sp,0x20007800
    tail marker
