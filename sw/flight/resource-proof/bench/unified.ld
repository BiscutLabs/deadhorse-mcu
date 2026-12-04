/* FPGA-only ABI3 fixture. The entire loaded prefix, including the bank
 * crossing, stays immutable. BSS and the stack follow the last instruction. */
ENTRY(_start)
MEMORY { APP (rwx) : ORIGIN = 0x20000000, LENGTH = 30K }
SECTIONS {
    .text : { KEEP(*(.text.start)) *(.text .text.*) } > APP
    .rodata : { *(.rodata .rodata.* .srodata .srodata.*) } > APP
    .data : { *(.data .data.* .sdata .sdata.*) } > APP
    ASSERT(SIZEOF(.data) == 0, "unexpected writable initializer in bench")
    .low_guard 0x20003000 : { KEEP(*(.bench_low)) } > APP
    .boundary_tx 0x20003ff8 : { KEEP(*(.bench_cross)) } > APP
    .upper_code 0x20004008 : { KEEP(*(.bench_exec)) } > APP
    .bss (NOLOAD) : {
        . = ALIGN(4); __bss_start = .;
        *(.bss .bss.* .sbss .sbss.* COMMON)
        . = ALIGN(4); __bss_end = .;
    } > APP
    .stack (NOLOAD) : {
        . = ALIGN(16); __stack_bottom = .; . += 1152; __stack_top = .;
    } > APP
    .upper_guard 0x20007000 (NOLOAD) : { KEEP(*(.bench_guard)) } > APP
    .upper_rx 0x20007010 (NOLOAD) : { KEEP(*(.bench_rx)) } > APP
    __app_used = . - ORIGIN(APP);
    ASSERT(SIZEOF(.boundary_tx) == 16 && SIZEOF(.upper_code) == 16, "upper execute/crossing layout")
    ASSERT(SIZEOF(.upper_guard) == 16 && SIZEOF(.upper_rx) == 16 && SIZEOF(.low_guard) == 32, "paired guard layout")
    ASSERT(__app_used + 960 <= LENGTH(APP), "F01 unified application SRAM margin")
}
