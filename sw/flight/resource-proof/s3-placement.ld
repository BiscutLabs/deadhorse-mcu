/* F01 placement experiment for the S3 QEMU fixture. The cold address is a
 * stand-in for separately provisioned data. This file does not define a
 * flight flash layout or a bootable application. */
ENTRY(_start)
MEMORY
{
    APP (rwx) : ORIGIN = DEFINED(f01_qemu_replay) ? 0x80000000 : 0x20000000, LENGTH = 14K
    COLD (r)  : ORIGIN = DEFINED(f01_qemu_replay) ? 0x80ff0000 : 0x10ff0000, LENGTH = 8K
}

SECTIONS
{
    .imu_config : { KEEP(*(.rodata.bmi270_config_file)) } > COLD
    ASSERT(SIZEOF(.imu_config) == 8192, "expected the pinned BMI270 asset")

    .text : { KEEP(*(.text.start)) *(.text .text.*) } > APP
    .rodata : { *(.rodata .rodata.* .srodata .srodata.*) } > APP

    /* ROM validates immutable image bytes on a warm boot. Charge the data
     * template and its separate writable copy, including alignment. */
    .template ALIGN(4) (NOLOAD) : {
        __data_load = .;
        . += SIZEOF(.data);
    } > APP
    .data : AT(__data_load) {
        __data_begin = .;
        *(.data .data.* .sdata .sdata.*)
        __data_end = .;
    } > APP
    .bss (NOLOAD) : {
        . = ALIGN(16);
        __bss_start = .;
        *(.bss .bss.* .sbss .sbss.* COMMON)
        __bss_end = .;
    } > APP

    .stack (NOLOAD) : {
        . = ALIGN(16);
        __stack_bottom = .;
        . += 1152; /* Main and interrupt stack allocation in plan 17. */
        __stack_top = .;
    } > APP
    __app_used = __stack_top - ORIGIN(APP);
    ASSERT(__app_used + 960 <= LENGTH(APP), "F01 application SRAM margin")
}
