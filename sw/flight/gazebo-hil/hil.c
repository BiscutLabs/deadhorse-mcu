/* Peripheral-boundary Gazebo bench image. One fresh BMI burst advances
 * one 1 ms controller step; the independent PWM timer runs in wall time. */
#include "control.h"
#include "soc.h"
#include "spi_host_regs.h"
#include "dma_regs.h"
#include "timers_regs.h"
#include "pinmux_regs.h"

#define REG(base, offset) (*(volatile uint32_t *)((uintptr_t)(base) + (offset)))
#define SPI(offset) REG(DH_SOC_SPI_HOST_BASE, offset)
#define DMA(offset) REG(DH_SOC_DMA_BASE, offset)
#define TIMER(offset) REG(DH_SOC_GENERAL_TIMERS_BASE, offset)
#define MUX(offset) REG(DH_SOC_PINMUX_BASE, offset)

enum {
    BMI_ID = 0x00, BMI_STATUS = 0x03, BMI_DATA = 0x0c,
    READ = 0x80, FRESH_AG = 0xc0, BURST_BYTES = 16,
    DMA_CHANNEL = 3, SPI_RX_ENDPOINT = 7, DMA_BIT = 1 << DMA_CHANNEL,
    PERIOD_US = 4000, STALE_US = 2000000, TRANSFER_TIMEOUT_US = 2000
};

static state_t controller;
static inputs_t input;
static volatile uint8_t received[BURST_BYTES] __attribute__((aligned(4)));

#if defined(GAZEBO_NATIVE_RT)
#include "native_rt_io.h"
#elif defined(GAZEBO_NATIVE_SIL)
/* SIL samples the same compare values before external pin timing is modeled. */
#include "native_io.h"
#else
__attribute__((noreturn)) void hil_stop(void) {
    TIMER(DH_TIMERS_TIMER_RUN_OFFSET) = 0;
    for (;;) __asm__ volatile ("wfi");
}

static uint32_t now(void) {
    return TIMER(DH_TIMERS_TIME_VALUE_OFFSET);
}

static void read_registers(unsigned reg, unsigned length) {
    /* The first two bytes clock out address and dummy. DMA channel 3
     * transfers the entire SPI frame to SRAM, including those two bytes. */
    SPI(DH_SPI_HOST_LENGTH_OFFSET) = length;
    SPI(DH_SPI_HOST_COMMAND_OFFSET) = DH_SPI_HOST_COMMAND_APPLY_MASK;
    SPI(DH_SPI_HOST_TX_DATA_OFFSET) = READ | reg;
    if (length == BURST_BYTES) {
        #pragma GCC unroll 15
        for (unsigned n = 1; n < BURST_BYTES; ++n) SPI(DH_SPI_HOST_TX_DATA_OFFSET) = 0;
    } else {
        SPI(DH_SPI_HOST_TX_DATA_OFFSET) = 0;
        SPI(DH_SPI_HOST_TX_DATA_OFFSET) = 0;
    }
    DMA(DH_DMA_COUNT3_OFFSET) = length;
    uint32_t start = now();
    SPI(DH_SPI_HOST_COMMAND_OFFSET) = DH_SPI_HOST_COMMAND_START_MASK;
    DMA(DH_DMA_START_OFFSET) = DMA_BIT;
    while (DMA(DH_DMA_BUSY_OFFSET) & DMA_BIT)
        if (now() - start > TRANSFER_TIMEOUT_US) hil_stop();
    __asm__ volatile ("fence i,r" ::: "memory");
    if (DMA(DH_DMA_REMAINING3_OFFSET) != 0 ||
        DMA(DH_DMA_CURRENT3_OFFSET) != (uintptr_t)received + length ||
        (DMA(DH_DMA_EVENTS_OFFSET) & 0x8888u) != DMA_BIT ||
        SPI(DH_SPI_HOST_EVENTS_OFFSET) != DH_SPI_HOST_EVENTS_DONE_MASK)
        hil_stop();
    DMA(DH_DMA_EVENTS_OFFSET) = DMA_BIT;
    SPI(DH_SPI_HOST_EVENTS_OFFSET) = DH_SPI_HOST_EVENTS_DONE_MASK;
}
#endif

static int16_t axis(unsigned offset) {
    return (int16_t)(received[offset] | (uint16_t)received[offset + 1] << 8);
}

static unsigned pulse(int width) {
    return (unsigned)CLAMP(width, 1000, 2000);
}

static void publish(const outputs_t *out) {
    for (unsigned ch = 0; ch < 3; ++ch) {
        /* Historical mixer exports normalized motors as DShot counts.
         * Make the bench ESC interface a standard 1–2 ms PWM range. */
        unsigned us = 1000 + ((out->motor[ch] - 48u) * 1000 + 999) / 1999;
        TIMER(DH_TIMERS_COMPARE0_OFFSET + ch * 4) = pulse(us);
    }
    for (unsigned ch = 0; ch < 4; ++ch)
        TIMER(DH_TIMERS_COMPARE0_OFFSET + (ch + 3) * 4) = pulse(out->servo[ch]);
    int elevator = (int)out->servo[4] - 1500, rudder = (int)out->servo[5] - 1500;
    TIMER(DH_TIMERS_COMPARE7_OFFSET) = pulse(1500 + elevator + rudder);
    TIMER(DH_TIMERS_COMPARE8_OFFSET) = pulse(1500 + elevator - rudder);
    TIMER(DH_TIMERS_APPLY_OFFSET) = 0x1ff;
    if (TIMER(DH_TIMERS_CONFIG_ERROR_OFFSET)) hil_stop();
}

#ifdef GAZEBO_REALTIME
#include "realtime.h"
#endif

void hil_run(void) {
    TIMER(DH_TIMERS_TIMER_RUN_OFFSET) = 0;
    TIMER(DH_TIMERS_TIME_CONTROL_OFFSET) = 1;
    for (unsigned bank = 0; bank < 3; ++bank) {
        TIMER(DH_TIMERS_PERIOD0_OFFSET + bank * 4) = PERIOD_US - 1;
        TIMER(DH_TIMERS_PRESCALER0_OFFSET + bank * 4) = 7; /* 8 MHz / 8 */
    }
    for (unsigned ch = 0; ch < 9; ++ch) {
        TIMER(DH_TIMERS_CHANNEL_MODE0_OFFSET + ch * 4) = 5; /* PWM and output enable */
        MUX(DH_PINMUX_TIMER_SELECT0_OFFSET + ch * 4) = ch;
    }
    for (unsigned ch = 0; ch < 9; ++ch)
        if (MUX(DH_PINMUX_TIMER_ACTIVE0_OFFSET + ch * 4) != ch) hil_stop();

    SPI(DH_SPI_HOST_CONFIGURATION_OFFSET) = DH_SPI_HOST_CONFIGURATION_ENABLE_MASK;
    SPI(DH_SPI_HOST_DIVIDER_OFFSET) = 3;
    DMA(DH_DMA_ADDRESS3_OFFSET) = (uintptr_t)received;
    DMA(DH_DMA_ENDPOINT3_OFFSET) = SPI_RX_ENDPOINT;
    read_registers(BMI_ID, 3);
    if (received[2] != 0x24) hil_stop();

    ctrl_init(&controller);
    for (unsigned n = 0; n < 3; ++n) controller.p.gyro_bias[n] = 0;
    /* Prototype trim follows the documented 2.5 kg, 25 N/motor plant.
     * FLU positive pitch needs less front thrust. Positive yaw needs less
     * forward tilt on the left. The commanded attitude is level hover. */
    controller.p.front_share = N(5.0 / 14.0);
    controller.p.rear_share = N(2.0 / 7.0);
    controller.p.mix_pitch = -controller.p.mix_pitch;
    controller.p.yaw_tilt_gain = -controller.p.yaw_tilt_gain;
#ifdef GAZEBO_REALTIME
    rt_run();
#else
    input.thrust = N(0.980665);
    input.att_cmd[0] = Q(1);
    int running = 0;
    uint32_t last_sample = now();
    for (;;) {
        if (running && now() - last_sample >= STALE_US) hil_stop();
        read_registers(BMI_STATUS, 3);
        if ((received[2] & FRESH_AG) != FRESH_AG) continue;
        read_registers(BMI_DATA, BURST_BYTES);
        last_sample = now();
        for (unsigned n = 0; n < 3; ++n) {
            input.accel[n] = axis(2 + 2*n);
            input.gyro[n] = axis(8 + 2*n);
        }
        outputs_t outputs;
        control_step(&input, &controller, &outputs);
        publish(&outputs);
        if (!running) {
            TIMER(DH_TIMERS_TIMER_RUN_OFFSET) = 7;
            running = 1;
        }
    }
#endif
}
