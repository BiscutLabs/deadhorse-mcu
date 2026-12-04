ENTRY(_start)
MEMORY {
    APP (rwx) : ORIGIN = 0x20000000, LENGTH = DEFINED(f01_unified_ram) ? 30K : 14K
    FPGA_DATA (rw) : ORIGIN = 0x20004000, LENGTH = 16K
    PARAMETERS (r) : ORIGIN = 0x1000d000, LENGTH = 4K
    FACTORY (r) : ORIGIN = 0x1000e000, LENGTH = 8K
}
SECTIONS {
    .imu_config : { *(.rodata.bmi270_config_file) } > FACTORY
    .controller_template : { *(.factory.controller) } > PARAMETERS
    .text : {
        KEEP(*(.text.start))
        *(.text.before_vectors)
        . = ALIGN(DEFINED(f01_integrated) ? 256 : 1);
        *(.text.integrated_vectors)
        *(.text .text.*)
    } > APP
    .rodata : { *(.rodata .rodata.* .srodata .srodata.*) } > APP
    .template ALIGN(4) (NOLOAD) : { __data_load = .; . += SIZEOF(.data); } > APP
    .data : AT(__data_load) {
        __data_begin = .;
        *(.data .data.* .sdata .sdata.*)
        __data_end = .;
    } > APP
    ASSERT(DEFINED(f01_integrated) || SIZEOF(.data) == 0, "unhandled writable initializer")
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
    .fpga_runtime (NOLOAD) : {
        . += DEFINED(f01_history_bytes) ? f01_history_bytes : 0;
        *(.fpga_runtime .fpga_runtime.*)
    } > FPGA_DATA
    ASSERT(SIZEOF(.fpga_runtime) == 0 || DEFINED(f01_runtime_ram), "upper data requires FW14 FPGA")
    ASSERT(!DEFINED(f01_unified_ram) || !DEFINED(f01_runtime_ram), "choose one FPGA memory map")
}
