/* The upper bank is CPU data only. All DMA pages and the stack stay below
 * the ABI3 ceiling. The cold test runs before timer interrupts are enabled. */
enum { HISTORY_WORDS = 4096 };
/* The bench linker reserves this whole bank for the fixed-address sweep. */
static volatile uint32_t *const history = (volatile uint32_t *)0x20004000u;
static volatile uint32_t lower_guard;

static int check_runtime_bank(uint32_t seed) {
    lower_guard = ~seed;
    for (unsigned i = 0; i < HISTORY_WORDS; ++i)
        history[i] = seed ^ (0x9e3779b9u * i);
    for (unsigned i = HISTORY_WORDS; i-- > 0;)
        if (history[i] != (seed ^ (0x9e3779b9u * i))) return 0;
    if (lower_guard != ~seed) return 0;
    unsigned partner = ((uintptr_t)&lower_guard & 0x3fffu) / sizeof(uint32_t);
    lower_guard = seed;
    if (history[partner] != (seed ^ (0x9e3779b9u * partner))) return 0;
    volatile uint8_t *bytes = (volatile uint8_t *)&history[HISTORY_WORDS-1];
    volatile uint16_t *halves = (volatile uint16_t *)bytes;
    history[HISTORY_WORDS-1] = 0;
    for (unsigned i = 0; i < 4; ++i) bytes[i] = 0x11 * (i+1);
    if (history[HISTORY_WORDS-1] != 0x44332211u) return 0;
    halves[1] = 0xacbd;
    if (history[HISTORY_WORDS-1] != 0xacbd2211u) return 0;
    halves[0] = 0x1234;
    if (history[HISTORY_WORDS-1] != 0xacbd1234u) return 0;
    history[HISTORY_WORDS-1] = seed ^ (0x9e3779b9u * (HISTORY_WORDS-1));
    return lower_guard == seed;
}
