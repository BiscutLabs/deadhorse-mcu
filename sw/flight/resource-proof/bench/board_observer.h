/* J13-only observer. Keep all actuator pad drivers disabled. */
enum { READ_COUNT = FRAME_COUNT * CONTROL_DIV, RECEIPT_WORDS = 8 + READ_COUNT + FRAME_COUNT };
#ifndef BOARD_STREAM
static uint32_t latency[READ_COUNT], control_elapsed[FRAME_COUNT];
#endif
static uint32_t digest, nonce;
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
#ifdef BOARD_STREAM
#include "stream_observer.h"
#endif
#ifdef F01_RUNTIME_RAM
#include "runtime_bank.h"
#endif
#ifdef F01_UNIFIED_SRAM
#include "unified_probe.h"
#endif
static void report_bench(void) {
#ifdef F01_UNIFIED_SRAM
    check_guards();
    uint32_t words[14]={0x55313046,nonce,FRAME_COUNT,irq_count,digest,max_frame_cycles,
                        max_transfer,max_control,8000000,upper_result,high_guard[3],
                        rx_digest,(uintptr_t)log_pages,0};
#elif defined(BOARD_STREAM)
    uint32_t words[10]={0x53313046,nonce,FRAME_COUNT,irq_count,digest,max_frame_cycles,
                        max_transfer,max_control,8000000,0};
#else
    uint32_t words[RECEIPT_WORDS];
    words[0]=0x42313046; words[1]=nonce; words[2]=READ_COUNT; words[3]=irq_count;
    words[4]=digest; words[5]=max_frame_cycles;
    for (unsigned i=0; i<READ_COUNT; ++i) words[6+i] = latency[i];
    for (unsigned i=0; i<FRAME_COUNT; ++i) words[6+READ_COUNT+i] = control_elapsed[i];
    words[RECEIPT_WORDS-2] = 8000000;
#endif
    const unsigned word_count=sizeof words / sizeof words[0];
    uint32_t crc=~0u;
    for (unsigned i=0; i<word_count-1; ++i) {
        for (unsigned k=0; k<4; ++k) {
            crc ^= (words[i] >> (8*k)) & 255;
            for (unsigned j=0; j<8; ++j) crc=(crc>>1)^((0u-(crc&1))&0xedb88320u);
        }
    }
    words[word_count-1]=~crc;
    for (;;) {
        for (unsigned i=0; i<word_count; ++i)
            for (unsigned j=0; j<4; ++j) put_byte(words[i] >> (8*j));
        for (;;) {
            int cmd = get_byte();
            if (cmd == 'R') break;
#ifdef F01_RUNTIME_RAM
            if (cmd == 'M') {
                for (unsigned j = 0; j < HISTORY_WORDS; ++j) {
                    unsigned word = history[j];
                    for (unsigned shift = 0; shift < 32; shift += 8) put_byte(word >> shift);
                }
            }
#endif
        }
    }
}
