/* Shared ROM memory map for C, reset assembly and the preprocessed linker script. */
#ifndef DH_ROM_LAYOUT_H
#define DH_ROM_LAYOUT_H
#ifndef DH_MAIN_SRAM_KIB
#define DH_MAIN_SRAM_KIB 16
#endif
#if DH_MAIN_SRAM_KIB != 16 && DH_MAIN_SRAM_KIB != 32
#error "Unsupported main SRAM geometry"
#endif

#define DH_MAIN_SRAM_END (0x20000000 + DH_MAIN_SRAM_KIB * 1024)
#define DH_CONFIG_BASE (DH_MAIN_SRAM_END - 0x800)
#define DH_CONTEXT_BASE (DH_CONFIG_BASE + 0x100)
#define DH_STAGING_BASE (DH_CONFIG_BASE + 0x180)
#define DH_GLOBALS_BASE (DH_CONFIG_BASE + 0x280)
#define DH_STACK_BASE (DH_MAIN_SRAM_END - 0x200)
#endif
