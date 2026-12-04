/* Application ROM loading supplies these immutable bytes on both sides of
 * 0x20004000. The instruction result depends on its actual execution PC. */
__asm__(".pushsection .bench_exec,\"ax\"\n.option push\n.option norvc\n"
        ".global upper_challenge\nupper_challenge:\nauipc t0,0\nxor a0,a0,t0\n"
        "xori a0,a0,0x3a5\nret\n.option pop\n.popsection");
extern unsigned upper_challenge(unsigned);
void f01_fault(void);

static const uint32_t low_guard[8] __attribute__((section(".bench_low"), aligned(4))) = {
    0x1f0e1000,0x1f0e1001,0x1f0e1002,0x1f0e1003,0x1f0e1004,0x1f0e1005,0x1f0e1006,0x1f0e1007
};
static const uint8_t cross_record[16] __attribute__((section(".bench_cross"), aligned(4))) = {
    0x26,0x48,0x93,0xad,0xf2,0x13,0x5d,0x70,0xd1,0x67,0x42,0xfe,0x8b,0x30,0x95,0x1c
};
static volatile uint32_t high_guard[4] __attribute__((section(".bench_guard"), aligned(4)));
static uint32_t upper_result, rx_digest;

static void check_guards(void) {
    const volatile uint32_t *low = low_guard;
    for (unsigned i=0; i<8; ++i)
        if (low[i] != 0x1f0e1000u+i) f01_fault();
    for (unsigned i=0; i<4; ++i)
        if (high_guard[i] != (nonce^(0x95ac3140u+i))) f01_fault();
}

static void spi_probe_command(void) {
    SPI(DH_SPI_HOST_TX_DATA_OFFSET) = 0x8c;
    for (unsigned i=1; i<16; ++i) SPI(DH_SPI_HOST_TX_DATA_OFFSET) = 0;
    SPI(DH_SPI_HOST_COMMAND_OFFSET) = DH_SPI_HOST_COMMAND_START_MASK;
}

static void check_unified_sram(void) {
    upper_result = upper_challenge(nonce);
    for (unsigned i=0; i<4; ++i) high_guard[i] = nonce^(0x95ac3140u+i);
    check_guards();
    descriptor(2, (uintptr_t)cross_record, sizeof cross_record, 0);
    DMA(DH_DMA_START_OFFSET) = 4;
    while (DMA(DH_DMA_BUSY_OFFSET) & 4) {}
    if ((DMA(DH_DMA_EVENTS_OFFSET) & 0x4444u) != 4 ||
        DMA(DH_DMA_CURRENT2_OFFSET) != (uintptr_t)cross_record+16) f01_fault();
    DMA(DH_DMA_EVENTS_OFFSET) = 4;

    /* First read the same bus through the FIFO under CPU control. Invert
     * every expected byte in SRAM before repeating through DMA. This works
     * with the stable idle input on the bare board or a deterministic peer. */
    uint8_t expected[16];
    spi_probe_command();
    while (!(SPI(DH_SPI_HOST_EVENTS_OFFSET) & DH_SPI_HOST_EVENTS_DONE_MASK)) {}
    for (unsigned i=0; i<16; ++i) {
        if (!(SPI(DH_SPI_HOST_STATUS_OFFSET) & DH_SPI_HOST_STATUS_RX_VALID_MASK)) f01_fault();
        expected[i] = SPI(DH_SPI_HOST_RX_DATA_OFFSET);
        SPI(DH_SPI_HOST_COMMAND_OFFSET) = DH_SPI_HOST_COMMAND_RX_POP_MASK;
        imu_bytes[i] = ~expected[i];
    }
    SPI(DH_SPI_HOST_EVENTS_OFFSET) = DH_SPI_HOST_EVENTS_DONE_MASK;
    descriptor(3, (uintptr_t)imu_bytes, sizeof imu_bytes, 7);
    __asm__ volatile ("fence w,o" ::: "memory");
    DMA(DH_DMA_START_OFFSET) = 8;
    spi_probe_command();
    while (DMA(DH_DMA_BUSY_OFFSET) & 8) {}
    dh_ring_acquire();
    if ((DMA(DH_DMA_EVENTS_OFFSET) & 0x8888u) != 8 ||
        DMA(DH_DMA_CURRENT3_OFFSET) != (uintptr_t)imu_bytes+16 ||
        SPI(DH_SPI_HOST_EVENTS_OFFSET) != DH_SPI_HOST_EVENTS_DONE_MASK) f01_fault();
    rx_digest = 2166136261u;
    for (unsigned i=0; i<16; ++i) {
        if (imu_bytes[i] != expected[i]) f01_fault();
        rx_digest = (rx_digest ^ imu_bytes[i])*16777619u;
    }
    DMA(DH_DMA_EVENTS_OFFSET) = 8;
    SPI(DH_SPI_HOST_EVENTS_OFFSET) = DH_SPI_HOST_EVENTS_DONE_MASK;
    check_guards();
}
