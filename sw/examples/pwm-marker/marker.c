/* Non-flight application. The nine timer pins identify which boot image ran. */
#include <stdint.h>
#include "soc.h"
#include "timers_regs.h"
#include "pinmux_regs.h"

static inline void write_reg(uintptr_t base, unsigned offset, uint32_t value) {
    *(volatile uint32_t *)(base+offset) = value;
}

void marker(void) {
#ifdef MARKER_FROM_TAIL
    extern const volatile uint32_t last_marker;
    const uint32_t base_us = last_marker;
#else
    const uint32_t base_us = MARKER_BASE_US;
#endif
    uintptr_t timers = DH_SOC_GENERAL_TIMERS_BASE;
    write_reg(timers,DH_TIMERS_TIMER_RUN_OFFSET,0);
    for (unsigned bank=0; bank<3; ++bank) {
        write_reg(timers,DH_TIMERS_PERIOD0_OFFSET+4*bank,3999);
        write_reg(timers,DH_TIMERS_PRESCALER0_OFFSET+4*bank,7);
    }
    for (unsigned i=0; i<9; ++i) {
        write_reg(DH_SOC_PINMUX_BASE,DH_PINMUX_TIMER_SELECT0_OFFSET+4*i,i);
        write_reg(timers,DH_TIMERS_CHANNEL_MODE0_OFFSET+4*i,5);
        write_reg(timers,DH_TIMERS_COMPARE0_OFFSET+4*i,base_us+5*i);
    }
    write_reg(timers,DH_TIMERS_APPLY_OFFSET,0x1ff);
    write_reg(timers,DH_TIMERS_TIMER_RUN_OFFSET,7);
    for (;;) __asm__ volatile("wfi");
}
