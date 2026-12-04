/* Fixed-point bench wire format. The first 48 bytes are a known payload.
 * Four little-endian words follow: sequence, cycle stamp, most recently
 * published control digest, and IEEE CRC-32 over the preceding 60 bytes. */
static uint32_t crc_table[16], prefix_crc;
static volatile uint32_t published_digest;
static volatile unsigned max_transfer;
static unsigned max_control;

static uint32_t crc_byte(uint32_t crc, uint8_t value) {
    crc ^= value;
    crc = (crc >> 4) ^ crc_table[crc & 15];
    return (crc >> 4) ^ crc_table[crc & 15];
}

static void prepare_record(void) {
    for (unsigned n=0; n<16; ++n) {
        uint32_t crc=n;
        for (unsigned bit=0; bit<4; ++bit) crc=(crc>>1)^((0u-(crc&1))&0xedb88320u);
        crc_table[n]=crc;
    }
    prefix_crc=~0u;
    for (unsigned n=0; n<48; ++n) {
        record[n]=3*n;
        prefix_crc=crc_byte(prefix_crc, record[n]);
    }
}

static void put_word(unsigned offset, uint32_t word) {
    for (unsigned n=0; n<4; ++n) record[offset+n]=(uint8_t)(word>>(8*n));
}

static void fill_record(unsigned sequence) {
    put_word(48, sequence);
    put_word(52, ticks());
    put_word(56, published_digest);
    uint32_t crc=prefix_crc;
    for (unsigned n=48; n<60; ++n) crc=crc_byte(crc, record[n]);
    put_word(60, ~crc);
    __asm__ volatile ("fence w,o" ::: "memory");
}

static void observe_transfer(unsigned index, unsigned cycles) {
    (void)index;
    if (cycles>max_transfer) max_transfer=cycles;
}
static void observe_control(unsigned index, unsigned cycles) {
    (void)index;
    if (cycles>max_control) max_control=cycles;
}
