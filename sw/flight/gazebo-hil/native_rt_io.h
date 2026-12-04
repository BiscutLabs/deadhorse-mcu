/* Native 500 Hz SIL peer. Only host builds include this adapter. */
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint32_t native_timers[256], native_mux[256], native_spi[256], native_dma[256];
static uint16_t native_axes[6], active_widths[9];
static uint8_t native_rx[96];
static uint32_t native_us, frame_start;
static unsigned native_rx_count, native_fresh, sequence, started, prior_run;

#undef TIMER
#undef MUX
#undef SPI
#undef DMA
#define TIMER(offset) native_timers[(offset)/4]
#define MUX(offset) native_mux[(offset)/4]
#define SPI(offset) native_spi[(offset)/4]
#define DMA(offset) native_dma[(offset)/4]

static void hil_stop(void) {
    fprintf(stderr, "native RT controller halted at tick %u\n", sequence);
    exit(1);
}

static uint32_t now(void) { return native_us; }

static void read_registers(unsigned reg, unsigned length) {
    if (reg == BMI_ID && length == 3) { received[2] = 0x24; return; }
    if (reg == BMI_STATUS && length == 3) {
        received[2] = native_fresh ? FRESH_AG : 0;
        return;
    }
    if (reg != BMI_DATA || length != BURST_BYTES || !native_fresh) hil_stop();
    for (unsigned i=0; i<6; ++i) {
        received[2+2*i] = (uint8_t)native_axes[i];
        received[3+2*i] = (uint8_t)(native_axes[i] >> 8);
    }
    native_fresh = 0;
}

static void adopt_widths(void) {
    for (unsigned i=0; i<9; ++i)
        active_widths[i] = TIMER(DH_TIMERS_COMPARE0_OFFSET+4*i);
}

static unsigned nibble(unsigned char ch) {
    if (ch >= '0' && ch <= '9') return ch-'0';
    ch = (unsigned char)tolower(ch);
    if (ch >= 'a' && ch <= 'f') return ch-'a'+10;
    hil_stop(); return 0;
}

#ifdef GAZEBO_POSITION
static void position_native_trace(unsigned sequence,uint32_t stamp);
#endif

static void native_next(void) {
    unsigned run = TIMER(DH_TIMERS_TIMER_RUN_OFFSET) == 7;
    if (started) {
#ifdef GAZEBO_POSITION
        if (getenv("DH_POSITION_TRACE")) position_native_trace(sequence,native_us);
#endif
#ifdef GAZEBO_ALTITUDE
        extern volatile unsigned alt_mode;
        extern volatile num alt_target_m, alt_estimate_m, alt_command;
        if (getenv("DH_ALT_TRACE"))
            fprintf(stderr,"%u %u %u %d %d %d\n",sequence,native_us,alt_mode,
                    alt_target_m,alt_estimate_m,alt_command);
#endif
        if (run && !prior_run) { adopt_widths(); frame_start = now(); }
        printf("PWM %u", sequence++);
        for (unsigned i=0; i<9; ++i) printf(" %u", run ? (unsigned)active_widths[i] : 0);
        putchar('\n');
    } else { puts("READY"); started = 1; }
    prior_run = run;
    fflush(stdout);
    char line[320];
    if (!fgets(line, sizeof(line), stdin)) exit(ferror(stdin) ? 1 : 0);
    if (!strchr(line, '\n') && !feof(stdin)) hil_stop();
    char *token = strtok(line, " \n\r\t");
    if (!token) hil_stop();
    if (!strcmp(token, "quit") && !strtok(NULL, " \n\r\t")) exit(0);
    native_fresh = strcmp(token, "no-imu") != 0;
    if (native_fresh) {
        for (unsigned i=0; i<6; ++i) {
            if (!token) hil_stop();
            char *end;
            long value = strtol(token, &end, 10);
            if (end == token || *end || value < -32768 || value > 32767) hil_stop();
            native_axes[i] = (uint16_t)value;
            if (i<5) token = strtok(NULL, " \n\r\t");
        }
    }
    token = strtok(NULL, " \n\r\t");
    native_rx_count = 0;
    if (token && strcmp(token, "-")) {
        size_t chars = strlen(token);
        if (chars%2 || chars/2 > sizeof(native_rx)) hil_stop();
        for (size_t i=0; i<chars; i+=2)
            native_rx[native_rx_count++] = (nibble(token[i])<<4) | nibble(token[i+1]);
    }
    if (strtok(NULL, " \n\r\t")) hil_stop();
    native_us += 2000;
    /* On a timer rollover the previous shadow becomes active before this
     * release computes the next shadow. The output peer reports active PWM. */
    if (run && now()-frame_start >= PERIOD_US) {
        frame_start = now(); adopt_widths();
    }
}

void hil_run(void);
int main(void) {
    for (unsigned i=0; i<9; ++i) MUX(DH_PINMUX_TIMER_ACTIVE0_OFFSET+4*i) = i;
    hil_run();
    return 1;
}
