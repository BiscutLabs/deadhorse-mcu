# F01 Prove timing, RAM and sustained storage

## Assignment and inputs

Unassigned. FW9 selects a durable recorder on the third application UART. FW10 retains the open ≥4 MHz SPI requirement. Use the existing chip, production image ABI and plan §CPU/§Memory. Estimated effort is 4–7 engineer-days, assuming the named inputs are available.

Read first: [flight plan](../17-flight-firmware.md), [target and test rules](../13-test-environment.md) and [task-specific reference](../../spec/soc-production-measurements.md). Skills: deadhorse-task-execution and reference-model-testing.

## Scope and deliverables

Build a representative complete armed call graph and the cold/startup closure in all three numerical profiles. Exercise sensor DMA, CRSF/GPS, worst aligned releases, timer banks, log drain and power/reset in the same image. Produce ELF/map, disassembly, trap stack analysis, schematic of memory ownership and per-job cycle trace. Record what remains synthetic. May change only the assigned application, host/test fixtures and task report relevant to this scope after assignment. Generated traces, maps and logs belong under build/. This brief authorizes no changes to the MCU or historical measurement baselines.

## Acceptance

Compare measured per-release worst cycles and bounded interference to 8,000/16,000 and each assigned envelope. Count missed releases, output skew, ring laps and actual IRQ entries. Confirm the measured worst plus bounded outstanding work fits with the proposed slack. Check each SRAM byte, 14,336 B ABI, both 1 KiB lite halves and the 960 B main reserve. Bound flash instruction stalls and verify CRC-covered entry/boot for each slot. In one loaded run, sustain 64 kB/s to the third-UART recorder for 600 s with control, CRSF/GPS RX and BMI270 DMA active. Require zero missed control deadlines, a maximum 14-byte payload read time <150 µs from driver request through final byte in SRAM, and gap-free media readback of all 600,000 records by sequence and CRC after flush and power-cycle. Report SCLK separately and leave the ≥4 MHz clause open. Quantify bare wire rate separately. Inject queue starvation, an over-budget stack and a delayed interrupt. Retain first failure.

Proposed acceptance entry point (future, unverified): `python tools/env/run.py run -- python dv/flight/check.py --task F01 --output build/flight/F01`. The assigned task supplies its runnable checks and machine-readable evidence, including hardware capture IDs where applicable. An unavailable physical target remains open. Record commands, source revision, configuration, measured or estimated numbers and all negative controls in the task report.

## Stop conditions

Escalate if the complete workload cannot meet either the accepted rate or the RAM/ABI envelope, the storage guarantee needs different hardware, or cold executable segments need a new boot contract.
