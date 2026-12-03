# F03 Integrate scheduled I/O on the production HAL

## Assignment and inputs

Depends on F01. Use the approved third-UART recorder path and the existing SPI host. Use F02 vectors when available. Estimated effort is 5–8 engineer-days, assuming the named inputs are available.

Read first: [flight plan](../17-flight-firmware.md), [target and test rules](../13-test-environment.md) and [task-specific reference](../../../sw/hal/README.md). Skills: deadhorse-task-execution and reference-model-testing.

## Scope and deliverables

Implement the timebase, bounded dispatcher, DMA owners, timestamped BMI270, MS5611 PROM/conversions, UBX, IST8310, CRSF RX/TX and validated battery input. Derive register definitions from the generated map. Publish typed timestamped samples and health. Implement run/disarmed resource profiles. May change only the assigned application, host/test fixtures and task report relevant to this scope after assignment. Generated traces, maps and logs belong under build/. This brief authorizes no changes to the MCU or historical measurement baselines.

## Acceptance

Use bus-level independent models and actual firmware. Measure timer-bank deadlines while BMI270 DMA, control, CRSF/GPS RX and recorder TX run together. Require each 14-byte payload read to complete in <150 µs from driver request through final byte available in SRAM, including setup, command and dummy bytes. Record the maximum, CS-to-completion, DRDY-to-publication and observed SCLK separately. Keep the ≥4 MHz R-PER-2 clause open. Check actual FIFO reservation/dummy bytes, CRC resync, ring lap, timestamp rollover, sensor identity, I2C stuck bus, interrupt storms, DMA error and deadlines under full line occupancy. Corrupt one sensor byte and suppress one DMA completion; both must be observable. No loop-blocking retries.

Proposed acceptance entry point (future, unverified): `python tools/env/run.py run -- python dv/flight/check.py --task F03 --output build/flight/F03`. The assigned task supplies its runnable checks and machine-readable evidence, including hardware capture IDs where applicable. Record unavailable physical-device checks in F08. Prototype acceptance uses the capable targets specified above. Record commands, source revision, configuration, measured or estimated numbers and all negative controls in the task report.

## Stop conditions

Stop if a driver needs a new peripheral, timer or DMA endpoint, if an essential measurement cannot meet its deadline, or any acceptance limit needs changing.
