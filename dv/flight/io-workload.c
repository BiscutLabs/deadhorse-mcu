/* Test payload for the production ROM. All actuator outputs stay disabled. */
#include "control.h"
#include "dma_ring.h"
#include "spi_host_regs.h"
#include "uart_regs.h"

#define MMIO(base, offset) (*(volatile uint32_t *)((uintptr_t)(base) + (offset)))
#define SPI(offset) MMIO(DH_SOC_SPI_HOST_BASE, offset)
#define DMA(offset) MMIO(DH_SOC_DMA_BASE, offset)
#define MARK(label) __asm__ volatile (".globl " #label "\n" #label ": nop" ::: "memory")
#ifdef BOARD_OBSERVE
#include "bench/board_observer.h"
#endif

static state_t controller;
static inputs_t input;
static outputs_t outputs;
static dh_dma_ring radio, gps;
uint8_t radio_bytes[256], gps_bytes[256];
volatile uint8_t imu_bytes[16] __attribute__((aligned(4)));
static uint8_t record[64];

static void uart(unsigned base, unsigned enable, unsigned increment) {
    MMIO(base, DH_UART_CONFIGURATION_OFFSET) = enable;
    MMIO(base, DH_UART_BAUD_OFFSET) = increment;
    MMIO(base, DH_UART_COMMAND_OFFSET) = DH_UART_COMMAND_APPLY_MASK;
}

static void descriptor(unsigned channel, uintptr_t address, unsigned count, unsigned endpoint) {
    DMA(DH_DMA_ADDRESS0_OFFSET + 4 * channel) = address;
    DMA(DH_DMA_COUNT0_OFFSET + 4 * channel) = count;
    DMA(DH_DMA_ENDPOINT0_OFFSET + 4 * channel) = endpoint;
}

static int16_t sample(unsigned index) {
    return (int16_t)(imu_bytes[index] | (uint16_t)imu_bytes[index + 1] << 8);
}

/* All DMA buffers have one owner at a time. The timer IRQ publishes an IMU
 * sample for the next control epoch; foreground copies it before calculating. */
#include "timers_regs.h"
#define TIMER(offset) MMIO(DH_SOC_GENERAL_TIMERS_BASE, offset)
#define FRAME_COUNT 6
#ifdef NUM_FLOAT
#define CONTROL_DIV 2
#else
#define CONTROL_DIV 1
#endif
static volatile unsigned requests, records, readbacks;
static volatile int16_t last_accel[3], last_gyro[3];
static volatile unsigned received_checksum;

__attribute__((noreturn, noinline)) void f01_fault(void) {
    for (;;) {}
}

static void drain_ring(dh_dma_ring *ring, volatile uint8_t *bytes) {
    unsigned available;
    if (!dh_dma_ring_available(ring, &available)) f01_fault();
    unsigned checksum = received_checksum;
    for (unsigned i = 0; i < available; ++i) checksum += bytes[(ring->read + i) & 255];
    received_checksum = checksum;
    if (!dh_dma_ring_advance(ring, available)) f01_fault();
}

__attribute__((noinline)) static void read_sample(void) {
    if (DMA(DH_DMA_BUSY_OFFSET) & 8) f01_fault();
    dh_ring_acquire();
    for (unsigned n = 0; n < sizeof imu_bytes; ++n) {
        unsigned value;
        __asm__ volatile (".globl f01_readback\nf01_readback: lbu %0,0(%1)"
                          : "=r"(value) : "r"(&imu_bytes[n]) : "memory");
    }
    for (unsigned axis = 0; axis < 3; ++axis) {
        last_accel[axis] = sample(2 + 2 * axis);
        last_gyro[axis] = sample(8 + 2 * axis);
    }
    ++readbacks;
}

__attribute__((interrupt("machine"), aligned(4))) void timer_irq(void) {
#ifdef BOARD_OBSERVE
    ++irq_count;
#endif
    unsigned events = TIMER(DH_TIMERS_EVENTS_OFFSET) & 3;
    TIMER(DH_TIMERS_EVENTS_OFFSET) = events;
    if (events == 2 && records == requests && records < FRAME_COUNT * CONTROL_DIV) {
        if (DMA(DH_DMA_BUSY_OFFSET) & 4) f01_fault();
        unsigned frame = records;
        for (unsigned i = 0; i < sizeof record; ++i) record[i] = frame + 3 * i;
#ifdef STARVE_RECORDER
        if (frame != 1)
#endif
            DMA(DH_DMA_START_OFFSET) = 4;
        ++records;
        if (requests) read_sample();
    } else if (events == 1 && records == requests + 1) {
        MARK(f01_request);
#ifdef BOARD_OBSERVE
        unsigned start=ticks();
#endif
#ifndef ARM_AFTER_START
#ifdef PER_REQUEST_DESCRIPTOR
        descriptor(3, (uintptr_t)imu_bytes, sizeof imu_bytes, 7);
#endif
        DMA(DH_DMA_START_OFFSET) = 8;
#endif
        SPI(DH_SPI_HOST_TX_DATA_OFFSET) = 0x8c;
        #pragma GCC unroll 15
        for (unsigned i = 1; i < sizeof imu_bytes; ++i) SPI(DH_SPI_HOST_TX_DATA_OFFSET) = 0;
        SPI(DH_SPI_HOST_COMMAND_OFFSET) = DH_SPI_HOST_COMMAND_START_MASK;
#ifdef ARM_AFTER_START
        /* The SPI FIFO holds the whole incoming burst. Set up the receiver
         * during the command/dummy bytes while this non-nested ISR owns it. */
        descriptor(3, (uintptr_t)imu_bytes, sizeof imu_bytes, 7);
        DMA(DH_DMA_START_OFFSET) = 8;
#endif
#ifdef BOARD_OBSERVE
        while (DMA(DH_DMA_BUSY_OFFSET) & 8) {}
        dh_ring_acquire();
        latency[requests]=ticks()-start;
        if ((DMA(DH_DMA_EVENTS_OFFSET) & 0x8888u) != 8 ||
            DMA(DH_DMA_REMAINING3_OFFSET) != 0 ||
            DMA(DH_DMA_CURRENT3_OFFSET) != (uintptr_t)imu_bytes + sizeof imu_bytes ||
            SPI(DH_SPI_HOST_EVENTS_OFFSET) != DH_SPI_HOST_EVENTS_DONE_MASK) f01_fault();
        DMA(DH_DMA_EVENTS_OFFSET)=8;
        SPI(DH_SPI_HOST_EVENTS_OFFSET)=DH_SPI_HOST_EVENTS_DONE_MASK;
#endif
        ++requests;
        if (requests == FRAME_COUNT * CONTROL_DIV) TIMER(DH_TIMERS_TIMER_RUN_OFFSET) = 0;
    } else {
        f01_fault();
    }
}

void measure(void) {
    uart(DH_SOC_UART0_BASE, DH_UART_CONFIGURATION_TX_ENABLE_MASK | DH_UART_CONFIGURATION_RX_ENABLE_MASK, 7550);
#ifdef BOARD_OBSERVE
    /* FMC RX pins have no peers. Leave both receivers disabled on the bare board. */
    await_bench();
#else
    uart(DH_SOC_UART1_BASE, DH_UART_CONFIGURATION_RX_ENABLE_MASK, 3441);
    uart(DH_SOC_UART2_BASE, DH_UART_CONFIGURATION_RX_ENABLE_MASK, 944);
    if (!dh_dma_ring_start(&radio, 0, 1, (uintptr_t)radio_bytes, sizeof radio_bytes) ||
        !dh_dma_ring_start(&gps, 1, 2, (uintptr_t)gps_bytes, sizeof gps_bytes)) f01_fault();
#endif
    SPI(DH_SPI_HOST_CONFIGURATION_OFFSET) = DH_SPI_HOST_CONFIGURATION_ENABLE_MASK;
    SPI(DH_SPI_HOST_DIVIDER_OFFSET) = 3;
    SPI(DH_SPI_HOST_LENGTH_OFFSET) = sizeof imu_bytes;
    SPI(DH_SPI_HOST_COMMAND_OFFSET) = DH_SPI_HOST_COMMAND_APPLY_MASK;
    descriptor(2, (uintptr_t)record, sizeof record, 0);
#ifndef PER_REQUEST_DESCRIPTOR
    /* Dedicated channel, invariant across reads. START reloads this descriptor.
     * This is a separate startup experiment; the per-request case times all three writes. */
    descriptor(3, (uintptr_t)imu_bytes, sizeof imu_bytes, 7);
#endif
    ctrl_init(&controller);
    input.att_cmd[0] = Q(1);
    last_accel[2] = 2048;
    input.thrust = N(0.45);
    input.airspeed = N(12);
    input.trans = N(0.5);
    extern char vectors[];
    __asm__ volatile ("csrw mtvec, %0" :: "r"(vectors) : "memory");
    TIMER(DH_TIMERS_TIMER_RUN_OFFSET) = 0;
    TIMER(DH_TIMERS_PERIOD0_OFFSET) = 7999;
    TIMER(DH_TIMERS_PRESCALER0_OFFSET) = 0;
    TIMER(DH_TIMERS_CHANNEL_MODE0_OFFSET) = 1;  /* rollover, output disabled */
    TIMER(DH_TIMERS_CHANNEL_MODE1_OFFSET) = 2;  /* compare, output disabled */
    TIMER(DH_TIMERS_COMPARE1_OFFSET) = 5700;
    TIMER(DH_TIMERS_APPLY_OFFSET) = 3;
    TIMER(DH_TIMERS_EVENTS_OFFSET) = 3;
    TIMER(DH_TIMERS_IRQ_ENABLE_OFFSET) = 3;
    __asm__ volatile ("csrw mie, %0\ncsrsi mstatus, 8"
                      :: "r"(1u << (16 + DH_SOC_GENERAL_TIMERS_FAST_IRQ)) : "memory");
    MARK(f01_ready);
#ifdef BOARD_OBSERVE
    first_epoch=ticks();
#endif
    TIMER(DH_TIMERS_TIMER_RUN_OFFSET) = 1;
#ifdef DELAY_TIMER_IRQ
    __asm__ volatile ("csrci mstatus, 8" ::: "memory");
    unsigned start, now;
    __asm__ volatile ("csrr %0,mcycle" : "=r"(start));
    do { __asm__ volatile ("csrr %0,mcycle" : "=r"(now)); } while (now - start < 9000);
    __asm__ volatile ("csrsi mstatus, 8" ::: "memory");
#endif
#ifdef EXCEED_STACK
    /* The monitor must see the bad SP before anything writes through it. */
    __asm__ volatile ("addi sp,sp,-1152\nnop\naddi sp,sp,1152" ::: "memory");
#endif
    for (unsigned frame = 0; frame < FRAME_COUNT; ++frame) {
        unsigned expected = frame * CONTROL_DIV + 1;
        while (requests < expected) {}
        if (requests != expected) f01_fault();
        for (unsigned axis = 0; axis < 3; ++axis) {
#ifdef BOARD_OBSERVE
            /* Repeatable known input, independent of the unconnected JB MISO. */
            input.accel[axis] = axis==2 ? 2048 : 0;
            input.gyro[axis] = 8*(int)frame - 15*(int)axis;
#else
            input.accel[axis] = last_accel[axis];
            input.gyro[axis] = last_gyro[axis];
#endif
        }
        MARK(f01_control);
#ifdef BOARD_OBSERVE
        control_started=ticks();
#endif
        control_step(&input, &controller, &outputs);
        MARK(f01_control_end);
#ifdef BOARD_OBSERVE
        control_elapsed[frame]=ticks()-control_started;
        for(unsigned i=0;i<3;++i) digest=digest*31+outputs.motor[i];
        for(unsigned i=0;i<6;++i) digest=digest*31+outputs.servo[i];
#endif
#ifdef HYBRID
        static float filtered_z;
        if (!(frame & 1)) {
            filtered_z += 0.125f * ((float)input.accel[2] - filtered_z);
            input.thrust = N(0.45) + (int)filtered_z;
        }
#endif
#ifdef BOARD_OBSERVE
        unsigned elapsed=ticks()-first_epoch-(frame+1)*8000;
        if (elapsed>max_frame_cycles) max_frame_cycles=elapsed;
#else
        drain_ring(&radio, radio_bytes);
        drain_ring(&gps, gps_bytes);
#endif
        MARK(f01_frame_done);
    }
    while (requests < FRAME_COUNT * CONTROL_DIV || (DMA(DH_DMA_BUSY_OFFSET) & 12)) {}
    __asm__ volatile ("csrci mstatus, 8" ::: "memory");
    read_sample();
    if (readbacks != requests) f01_fault();
    while (MMIO(DH_SOC_UART0_BASE, DH_UART_STATUS_OFFSET) &
           (DH_UART_STATUS_TX_BUSY_MASK | DH_UART_STATUS_TX_COUNT_MASK)) {}
#ifdef BOARD_OBSERVE
    report_bench();
#endif
}
