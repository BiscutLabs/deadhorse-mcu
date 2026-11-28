.section .start,"ax"
.global _start
_start:
  li a0,0x40001000
1:
  lw t0,12(a0)
  andi t0,t0,2
  beqz t0,1b
  lw a1,8(a0)
  li t0,2
  sw t0,4(a0)
  slli t0,a1,7
  srli a1,a1,25
  or a1,a1,t0
  li t0,IMAGE_WORD
  xor a1,a1,t0
2:
  lw t0,12(a0)
  andi t0,t0,1
  beqz t0,2b
  sw a1,0(a0)
  li t0,1
  sw t0,4(a0)
  j 1b
