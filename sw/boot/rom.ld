#include "layout.h"
ENTRY(_start)
MEMORY { ROM (rx) : ORIGIN = 0x80, LENGTH = 0xff80
         GLOBALS (rw) : ORIGIN = DH_GLOBALS_BASE, LENGTH = DH_STACK_BASE - DH_GLOBALS_BASE }
SECTIONS {
 .text : { KEEP(*(.text.start)) *(.text*) *(.rodata*) } > ROM
 .data : { *(.data*) *(.sdata*) } > GLOBALS
 .bss (NOLOAD) : { . = ALIGN(4); __bss_start = .; *(.bss*) *(.sbss*) *(COMMON) . = ALIGN(4); __bss_end = .; } > GLOBALS
 /DISCARD/ : { *(.comment) *(.riscv.attributes) *(.eh_frame*) }
 ASSERT(SIZEOF(.data)==0,"ROM globals must be zero-initialized")
 ASSERT(__bss_end<=DH_STACK_BASE,"ROM globals overflow")
}
