/* F01 cold-access diagnostic. Execute the same three instructions from
 * application SRAM and from a separately seeded, read-only flash fixture. */
#include "soc.h"
#include "qspi_regs.h"
#include "uart_regs.h"
#include <stdint.h>

#define REG(base, off) (*(volatile uint32_t *)((base) + (off)))
#define QSPI(off) REG(DH_SOC_QSPI_CONTROL_BASE, off)
#define UART(off) REG(DH_SOC_UART0_BASE, off)
#define FLASH_TEST (DH_SOC_XIP_BASE + 0xe000)

__asm__(".pushsection .text.local_step,\"ax\"\n.balign 4\n"
        ".global local_step\nlocal_step:\n.option push\n.option norvc\n"
        "addi a0,a0,1\naddi a0,a0,1\nret\n.option pop\n.popsection");
extern unsigned local_step(unsigned);
typedef unsigned (*step_fn)(unsigned);

__attribute__((noreturn, noinline)) void f01_fault(void) { for (;;) {} }
void timer_irq(void) { f01_fault(); }

static uint32_t ticks(void) {
    uint32_t value;
    __asm__ volatile ("csrr %0,mcycle" : "=r"(value) :: "memory");
    return value;
}

static void compete(void) {
    /* One read-only CS1 frame, all phases single-lane, longest legal settings. */
    QSPI(DH_QSPI_EVENTS_OFFSET) = 3;
    QSPI(DH_QSPI_LAUNCH_OFFSET) = 0x51535049;
    if (!(QSPI(DH_QSPI_STATUS_OFFSET) & DH_QSPI_STATUS_BUSY_MASK)) f01_fault();
}

__attribute__((noinline, noclone)) static unsigned time_call(step_fn fn) {
    unsigned begin = ticks();
    unsigned result = fn(40);
    unsigned elapsed = ticks() - begin;
    if (result != 42) f01_fault();
    return elapsed;
}

__attribute__((noinline, noclone)) static unsigned time_load(const volatile uint32_t *word) {
    unsigned begin = ticks();
    unsigned value = *word;
    unsigned elapsed = ticks() - begin;
    if (value != 0x00150513) f01_fault(); /* little-endian addi a0,a0,1 */
    return elapsed;
}

__attribute__((noinline)) static unsigned get_byte(void) {
    while (!(UART(DH_UART_STATUS_OFFSET) & DH_UART_STATUS_RX_VALID_MASK)) {}
    unsigned value = UART(DH_UART_RX_DATA_OFFSET);
    UART(DH_UART_COMMAND_OFFSET) = DH_UART_COMMAND_RX_POP_MASK;
    return value & 255;
}

void measure(void) {
    UART(DH_UART_CONFIGURATION_OFFSET) = DH_UART_CONFIGURATION_TX_ENABLE_MASK |
                                          DH_UART_CONFIGURATION_RX_ENABLE_MASK;
    UART(DH_UART_BAUD_OFFSET) = 7550;
    UART(DH_UART_COMMAND_OFFSET) = DH_UART_COMMAND_APPLY_MASK;
    while (get_byte() != 'G') {}
    uint32_t words[8];
    words[0] = 0x58313046;
    words[1] = 0;
    for (unsigned i=0; i<4; ++i) words[1] |= get_byte() << (8*i);
    QSPI(DH_QSPI_XIP_CONFIGURATION_OFFSET) = 0x307; /* 03, three address bytes */
    QSPI(DH_QSPI_XIP_TIMING_OFFSET) = 4;
    QSPI(DH_QSPI_XIP_APPLY_OFFSET) = 0x58495021;
    if (QSPI(DH_QSPI_XIP_STATUS_OFFSET) != DH_QSPI_XIP_STATUS_ENABLED_MASK) f01_fault();
    QSPI(DH_QSPI_CONFIGURATION_OFFSET) = 1 | (4 << 1) | (4 << 4) | DH_QSPI_CONFIGURATION_READ_DATA_MASK;
    QSPI(DH_QSPI_TIMING_OFFSET) = 255 | (31 << 8);
    QSPI(DH_QSPI_OPCODE_OFFSET) = 0x03;
    QSPI(DH_QSPI_ADDRESS_OFFSET) = 0;
    words[2] = time_load((const volatile uint32_t *)(uintptr_t)local_step);
    words[3] = time_load((const volatile uint32_t *)FLASH_TEST);
    compete();
    words[4] = time_load((const volatile uint32_t *)FLASH_TEST);
    if (QSPI(DH_QSPI_EVENTS_OFFSET) != DH_QSPI_EVENTS_DONE_MASK) f01_fault();
    words[5] = time_call(local_step);
    words[6] = time_call((step_fn)FLASH_TEST);
    compete();
    words[7] = time_call((step_fn)FLASH_TEST);
    if (QSPI(DH_QSPI_EVENTS_OFFSET) != DH_QSPI_EVENTS_DONE_MASK) f01_fault();
    for (unsigned i=0; i<sizeof words/sizeof words[0]; ++i) {
        for (unsigned j=0; j<4; ++j) {
            while (!(UART(DH_UART_STATUS_OFFSET) & DH_UART_STATUS_TX_READY_MASK)) {}
            UART(DH_UART_TX_DATA_OFFSET) = (words[i] >> (8*j)) & 255;
        }
    }
}
