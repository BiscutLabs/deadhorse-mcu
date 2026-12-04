# F01 Prove firmware timing, RAM and recorder throughput

## Assignment and inputs

FW13 makes F01 a pre-silicon firmware resource proof. FW9 selects a durable recorder on the third application UART. FW10 retains the open ≥4 MHz SPI requirement. Use the production SoC RTL, Nexys Video prototype, production image ABI and plan §CPU/§Memory. Estimated effort is 4–7 engineer-days, assuming the named inputs are available.

Read first: [flight plan](../17-flight-firmware.md), [target and test rules](../13-test-environment.md) and [task-specific reference](../../spec/soc-production-measurements.md). Skills: deadhorse-task-execution and reference-model-testing.

## Scope and deliverables

Integrate representative armed work and cold/startup in one resource-test image per numerical profile. Exercise the production I/O paths. Bound and label any stand-in jobs for functions delivered in F02–F06, then repeat affected measurements when those functions replace them. Exercise sensor DMA, CRSF/GPS, worst aligned releases, timer banks, log drain and power/reset in the same image. Produce ELF/map, disassembly, trap stack analysis, schematic of memory ownership and per-job cycle trace. Record what remains synthetic. May change only the assigned application, host/test fixtures and task report relevant to this scope after assignment. Generated traces, maps and logs belong under build/. This brief authorizes no changes to the MCU or historical measurement baselines.

## Acceptance

FW14 authorizes a unified 32 KiB main SRAM for the Nexys Video. The FPGA ROM loads the main application into a contiguous 30 KiB window and reserves the top 2 KiB. Verify cold-loaded instruction fetch and CPU data above the original boundary, independent contents on both sides, and peripheral DMA reads and writes at upper addresses. Check firmware allocation against the 960 B margin. Preserve the production 16 KiB ASIC and its existing ABI3 ROM, and report its 14 KiB application-window result alongside the FPGA result.

- **CPU and memory.** Compare each profile’s worst measured release and bounded interference to its 8,000- or 16,000-cycle budget and per-job allocations. Count misses, output skew, ring laps and IRQ entries. Verify main and interrupt stack bounds, the 14,336 B main ABI window and its 960 B reserve, both 1 KiB lite halves, flash stalls and CRC-checked boot from each slot.
- **Simultaneous load.** On production RTL or FPGA, drive independent BMI270 and CRSF/GPS protocol peers through the production peripherals while control, DMA, parsers and recorder TX run together. Exercise worst release alignments and ring wrap. Require zero control deadline misses and <150 µs from driver request through the final SRAM byte of each 14-byte payload. Report SCLK separately and keep the ≥4 MHz requirement open.
- **Sustained output.** Run timed control with simulated inputs on the Nexys Video. Capture 64 kB/s on the recorder UART for 600 s with zero missed deadlines. Verify all 600,000 records on the workstation by sequence and CRC. Credit the existing J13 baseline for the workload it exercised. Repeat measurements affected by changes in the integrated image. Physical media readback after flush and power-cycle belongs to F08.
- **Fault detection.** Inject queue starvation, an over-budget stack and a delayed interrupt. Retain the first failure.

F01 supplies the entry point `python tools/env/run.py run -- python dv/flight/check.py --task F01 --output build/flight/F01`. Its receipt identifies the integrated firmware checks above and records later F08 hardware qualification separately. Record commands, source revision, configuration, hardware capture IDs where applicable, measured or estimated numbers and all negative controls in the task report.

## Stop conditions

Escalate if the complete workload cannot meet either the accepted rate or the RAM/ABI envelope, the storage guarantee needs different hardware, or cold executable segments need a new boot contract.
