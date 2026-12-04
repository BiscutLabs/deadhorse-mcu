/* F01 disarmed startup through the production SPI host and read-only CS0 data. */
#include "bmi270.h"
#include "control.h"
#include "soc.h"
#include "qspi_regs.h"
#include "spi_host_regs.h"

#define REG(base, off) (*(volatile uint32_t *)((uintptr_t)(base) + (off)))
#define SPI(off) REG(DH_SOC_SPI_HOST_BASE, off)
#define QSPI(off) REG(DH_SOC_QSPI_CONTROL_BASE, off)

extern void f01_fault(void) __attribute__((noreturn));
static uint32_t upload_hash, uploaded;

static uint32_t cycles(void) {
    uint32_t result;
    __asm__ volatile ("csrr %0,mcycle" : "=r"(result));
    return result;
}

static void delay_us(uint32_t us, void *context) {
    (void)context;
    uint32_t start = cycles();
    while (cycles() - start < us * 8u) {}
}

static int8_t transfer(uint8_t address, const uint8_t *tx, uint8_t *rx, uint32_t count) {
    if (!count || count > 15) return -1;
    SPI(DH_SPI_HOST_LENGTH_OFFSET) = count + 1;
    SPI(DH_SPI_HOST_COMMAND_OFFSET) = DH_SPI_HOST_COMMAND_APPLY_MASK;
    SPI(DH_SPI_HOST_TX_DATA_OFFSET) = address;
    for (unsigned i = 0; i < count; i++) {
        uint8_t value = tx ? tx[i] : 0;
        SPI(DH_SPI_HOST_TX_DATA_OFFSET) = value;
        if (address == BMI2_INIT_DATA_ADDR) {
            upload_hash = (upload_hash ^ value) * 16777619u;
            ++uploaded;
        }
    }
    SPI(DH_SPI_HOST_COMMAND_OFFSET) = DH_SPI_HOST_COMMAND_START_MASK;
    uint32_t start = cycles();
    unsigned events;
    do {
        events = SPI(DH_SPI_HOST_EVENTS_OFFSET);
        if (cycles() - start > 8000) return -1;
    } while (!events);
    if (events != DH_SPI_HOST_EVENTS_DONE_MASK) return -1;
    SPI(DH_SPI_HOST_EVENTS_OFFSET) = events;
    SPI(DH_SPI_HOST_COMMAND_OFFSET) = DH_SPI_HOST_COMMAND_RX_POP_MASK; /* address echo */
    for (unsigned i = 0; i < count; i++) {
        if (rx) rx[i] = SPI(DH_SPI_HOST_RX_DATA_OFFSET);
        SPI(DH_SPI_HOST_COMMAND_OFFSET) = DH_SPI_HOST_COMMAND_RX_POP_MASK;
    }
    return 0;
}

static int8_t read_registers(uint8_t address, uint8_t *bytes, uint32_t length, void *context) {
    (void)context;
    return transfer(address, NULL, bytes, length); /* includes Bosch's SPI dummy byte */
}

static int8_t write_registers(uint8_t address, const uint8_t *bytes, uint32_t length, void *context) {
    (void)context;
    return transfer(address, bytes, NULL, length);
}

void f01_start_sensor(state_t *state) {
    struct bmi2_dev dev;
    for (unsigned i = 0; i < sizeof dev; ++i) ((uint8_t *)&dev)[i] = 0;
    dev.intf = BMI2_SPI_INTF;
    dev.intf_ptr = &dev;
    dev.read = read_registers;
    dev.write = write_registers;
    dev.delay_us = delay_us;
    dev.read_write_len = 14;  /* even payload plus address fits the 16-byte FIFO */
    QSPI(DH_QSPI_XIP_CONFIGURATION_OFFSET) = 0x307;
    QSPI(DH_QSPI_XIP_TIMING_OFFSET) = 4;
    QSPI(DH_QSPI_XIP_APPLY_OFFSET) = 0x58495021;
    if (QSPI(DH_QSPI_XIP_STATUS_OFFSET) != DH_QSPI_XIP_STATUS_ENABLED_MASK) f01_fault();
    SPI(DH_SPI_HOST_CONFIGURATION_OFFSET) = DH_SPI_HOST_CONFIGURATION_ENABLE_MASK;
    SPI(DH_SPI_HOST_DIVIDER_OFFSET) = 3;
    uploaded = 0;
    upload_hash = 2166136261u;
    if (bmi270_init(&dev) != BMI2_OK || uploaded != 8192 || upload_hash != EXPECT_CONFIG_FNV) f01_fault();
    uint8_t power;
    const uint8_t axes = BMI2_ACC_EN_MASK | BMI2_GYR_EN_MASK;
    if (bmi2_get_regs(BMI2_PWR_CTRL_ADDR, &power, 1, &dev) != BMI2_OK) f01_fault();
    power |= axes;
    if (bmi2_set_regs(BMI2_PWR_CTRL_ADDR, &power, 1, &dev) != BMI2_OK ||
        bmi2_get_regs(BMI2_PWR_CTRL_ADDR, &power, 1, &dev) != BMI2_OK ||
        (power & axes) != axes) f01_fault();
    ctrl_init(state);
    uint32_t checksum = 2166136261u;
    for (unsigned i = 0; i < sizeof *state; ++i)
        checksum = (checksum ^ ((uint8_t *)state)[i]) * 16777619u;
    if (checksum != EXPECT_TEMPLATE_FNV) f01_fault();
    QSPI(DH_QSPI_XIP_CONFIGURATION_OFFSET) = 0x306;
    QSPI(DH_QSPI_XIP_APPLY_OFFSET) = 0x58495021;
    if (QSPI(DH_QSPI_XIP_STATUS_OFFSET) & DH_QSPI_XIP_STATUS_ENABLED_MASK) f01_fault();
}
