ENTRY(_start)
MEMORY { APP (rwx) : ORIGIN = 0x20000000, LENGTH = 14K }
SECTIONS {
    .text : { KEEP(*(.text.start)) *(.text .text.*) } > APP
    .rodata : { *(.rodata .rodata.* .srodata .srodata.*) } > APP
    /* This particular diagnostic owns no writable initializers. */
    .data : { *(.data .data.* .sdata .sdata.*) } > APP
    ASSERT(SIZEOF(.data) == 0, "fixture must initialize every writable object at entry")
    .bss (NOLOAD) : {
        . = ALIGN(4);
        __bss_start = .;
        *(.bss .bss.* .sbss .sbss.* COMMON)
        . = ALIGN(4);
        __bss_end = .;
    } > APP
    .stack (NOLOAD) : {
        . = ALIGN(16);
        __stack_bottom = .;
        . += 1152;
        __stack_top = .;
    } > APP
    __app_used = __stack_top - ORIGIN(APP);
    ASSERT(__app_used + 960 <= LENGTH(APP), "F01 application SRAM margin")
}
