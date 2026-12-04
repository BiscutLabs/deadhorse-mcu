/* Host process adapter used only when compiling the optional native SIL. */
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint32_t native_timers[256], native_mux[256], native_dma[256], native_spi[256];
static uint16_t native_axes[6];
static unsigned sequence;
static int started;

#undef TIMER
#undef MUX
#undef SPI
#undef DMA
#define TIMER(offset) native_timers[(offset)/4]
#define MUX(offset) native_mux[(offset)/4]
#define SPI(offset) native_spi[(offset)/4]
#define DMA(offset) native_dma[(offset)/4]

static void hil_stop(void) {
    fputs("native controller stopped\n", stderr);
    exit(1);
}

/* SIL advances the controller once per line. Wall time is not modeled. */
static uint32_t now(void) { return sequence * 1000u; }

static void read_registers(unsigned reg, unsigned length) {
    if (reg == BMI_ID && length == 3) { received[2] = 0x24; return; }
    if (reg == BMI_DATA && length == BURST_BYTES) {
        for (unsigned i = 0; i < 6; ++i) {
            received[2 + 2*i] = (uint8_t)native_axes[i];
            received[3 + 2*i] = (uint8_t)(native_axes[i] >> 8);
        }
        return;
    }
    if (reg != BMI_STATUS || length != 3) hil_stop();
    if (!started) {
        puts("READY");
        started = 1;
    } else {
        if (TIMER(DH_TIMERS_APPLY_OFFSET) != 0x1ff || TIMER(DH_TIMERS_TIMER_RUN_OFFSET) != 7)
            hil_stop();
        printf("PWM %u", sequence++);
        for (unsigned i = 0; i < 9; ++i)
            printf(" %u", TIMER(DH_TIMERS_COMPARE0_OFFSET + 4*i));
        putchar('\n');
        TIMER(DH_TIMERS_APPLY_OFFSET) = 0;
    }
    fflush(stdout);
    char line[160];
    if (!fgets(line, sizeof(line), stdin)) exit(ferror(stdin) ? 1 : 0);
    line[strcspn(line,"\r\n")] = 0;
    if (strcmp(line, "quit") == 0) exit(0);
    char *cursor = line;
    for (unsigned i = 0; i < 6; ++i) {
        char *end;
        long value = strtol(cursor, &end, 10);
        if (cursor == end || value < -32768 || value > 32767) hil_stop();
        native_axes[i] = (uint16_t)value;
        cursor = end;
    }
    while (isspace((unsigned char)*cursor)) ++cursor;
    if (*cursor) hil_stop();
    received[2] = FRESH_AG;
}

void hil_run(void);
int main(void) {
    for (unsigned ch=0; ch<9; ++ch) MUX(DH_PINMUX_TIMER_ACTIVE0_OFFSET + ch*4) = ch;
    hil_run();
    return 1;
}
