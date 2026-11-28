/* Round 3 witness. Receives 32 package bits, forwards them to lite, and
   transmits exactly the word received from the mailbox. Key belongs only to lite. */
.section .start,"ax"
.global challenge_entry
challenge_entry:
  li s0,0x40012000
  li s1,0x40001000
  li t0,1
  sw t0,512(s0)
  sw t0,516(s0)
  sw t0,520(s0)
  li t0,4
  sw t0,0(s0)
  sw t0,4(s0)
  li s2,0
  li s3,0
  li s4,2
1:
  lw t0,8(s0)
  andi t1,t0,2
  bne t1,s4,1b
  andi t0,t0,1
  sll t0,t0,s3
  or s2,s2,t0
  xori s4,s4,2
  slli t1,s4,1
  sw t1,0(s0)
  addi s3,s3,1
  li t0,32
  bne s3,t0,1b
2:
  lw t0,12(s1)
  andi t0,t0,1
  beqz t0,2b
  sw s2,0(s1)
  li t0,1
  sw t0,4(s1)
3:
  lw t0,12(s1)
  andi t0,t0,2
  beqz t0,3b
  lw s2,8(s1)
  li t0,2
  sw t0,4(s1)
  li s3,32
  li s4,2
  li t0,5
  sw t0,4(s0)
4:
  lw t0,8(s0)
  andi t0,t0,2
  bne t0,s4,4b
  andi t0,s2,1
  slli t0,t0,2
  srli t1,s4,1
  or t0,t0,t1
  sw t0,0(s0)
  xori s4,s4,2
  srli s2,s2,1
  addi s3,s3,-1
  bnez s3,4b
5:
  lw t0,8(s0)
  andi t0,t0,2
  beqz t0,5b
  li t0,4
  sw t0,4(s0)
  j _start
