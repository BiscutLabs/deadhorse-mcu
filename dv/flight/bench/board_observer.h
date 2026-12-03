/* J13-only observer. Keep all actuator pad drivers disabled. */
static uint32_t latency[6], control_elapsed[6], digest, nonce;
static unsigned control_started, irq_count, max_frame_cycles, first_epoch;
static unsigned ticks(void) {
    unsigned t;
    __asm__ volatile ("csrr %0,mcycle" : "=r"(t) :: "memory");
    return t;
}
static int get_byte(void) {
    while (!(MMIO(DH_SOC_UART0_BASE,DH_UART_STATUS_OFFSET) & DH_UART_STATUS_RX_VALID_MASK)) {}
    unsigned value=MMIO(DH_SOC_UART0_BASE,DH_UART_RX_DATA_OFFSET);
    MMIO(DH_SOC_UART0_BASE,DH_UART_COMMAND_OFFSET)=DH_UART_COMMAND_RX_POP_MASK;
    return value & 255;
}
static void put_byte(unsigned b) {
    while (!(MMIO(DH_SOC_UART0_BASE,DH_UART_STATUS_OFFSET) & DH_UART_STATUS_TX_READY_MASK)) {}
    MMIO(DH_SOC_UART0_BASE,DH_UART_TX_DATA_OFFSET) = b & 255;
}
static void await_bench(void) {
    while (get_byte() != 'G') {}
    for (unsigned i=0; i<4; ++i) nonce |= (unsigned)get_byte() << (8*i);
}
static void report_bench(void) {
    uint32_t words[20];
    words[0]=0x42313046; words[1]=nonce; words[2]=6; words[3]=irq_count;
    words[4]=digest; words[5]=max_frame_cycles;
    for (unsigned i=0; i<6; ++i) {
        words[6+i] = latency[i];
        words[12+i] = control_elapsed[i];
    }
    words[18] = 8000000;
    uint32_t crc=~0u;
    for (unsigned i=0; i<19; ++i) {
        for (unsigned k=0; k<4; ++k) {
            crc ^= (words[i] >> (8*k)) & 255;
            for (unsigned j=0; j<8; ++j) crc=(crc>>1)^((0u-(crc&1))&0xedb88320u);
        }
    }
    words[19]=~crc;
    for (;;) {
        for (unsigned i=0; i<20; ++i)
            for (unsigned j=0; j<4; ++j) put_byte(words[i] >> (8*j));
        while (get_byte()!='R') {}
    }
}
