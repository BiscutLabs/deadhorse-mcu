# Flight firmware resource tests

These freestanding RISC-V images exercise the Deadhorse timer, sensor DMA, control loop and recorder queue. The control and estimator implementation lives in [loop-measurement/src](../loop-measurement/src). The boot ROM lives in [sw/boot](../../boot).

| Source | Purpose |
| --- | --- |
| `io-start.S`, `io-workload.c`, `io-bmi-startup.c` | Startup, interrupts, scheduled control and sensor initialization |
| `io.ld`, `s3-placement.ld` | Application placement and memory-budget experiments |
| `bench/` | Board firmware observations, unified SRAM boundary probes and candidate state layouts |
| `startup-copy.S`, `xip-workload.c` | Cold startup and flash access measurements |

The [board build and capture guide](../../../dv/flight/bench/README.md) runs these sources against simulated inputs. The host reference, peripheral models, capture tools and checkers live under `dv/flight`. Bitstreams, bundle binaries, ELF files and measurements go under `build/flight`.

For an ordinary integrated FPGA firmware image, generate its `soc.h` with `hw/top/reference/check_soc_map.py --fpga-unified-sram --output <fresh-build-directory>`, use that directory on the compiler include path, and link with `io.ld` and `-Wl,--defsym,f01_unified_ram=1` **before** the linker script. The FPGA linker allows 30 KiB of program and runtime and enforces a 960 B free margin. Package with `main_sram_kib=32` and a flash slot large enough for the main payload, lite payload, configuration and 256 B header. The board proof uses `bench/unified.ld` to force known instruction and DMA locations across the old boundary. The ASIC build uses the default map, linker and packaging geometry.
