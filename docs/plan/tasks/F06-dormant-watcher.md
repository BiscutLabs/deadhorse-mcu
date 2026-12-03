# F06 Qualify ground-only dormant and wake

## Assignment and inputs

F01, F03, F05; FW5 chosen; existing RV32E watcher, AON pad assignments and power contract. Estimated effort is 2–4 engineer-days, assuming the named inputs are available.

Read first: [flight plan](../17-flight-firmware.md), [target and test rules](../13-test-environment.md) and [task-specific reference](../06-power-clock-reset.md). Skills: deadhorse-task-execution and reference-model-testing.

## Scope and deliverables

Drive the selected watcher interface with modeled button, timer or radio events. Specify button debounce, timer deadline, packet checks/replay policy, mailbox handoff and wake counters. Estimate energy from measured digital state durations and explicitly assumed currents. F08 replaces those currents with MCU, radio and carrier rail measurements. May change only the assigned application, host/test fixtures and task report relevant to this scope after assignment. Generated traces, maps and logs belong under build/. This brief authorizes no changes to the MCU or historical measurement baselines.

## Acceptance

Verify entry refused while armed or busy, DMA/USB/timer quiescence, both SRAMs retained, perf watchdog freezes only through committed dormant/startup, lite watchdog survives, and valid wake resumes WFI. Inject invalid CRC, repeated input, wake during entry and lite hang. Measure wake stages and false positives on FPGA. Deliver the separate silicon LF accuracy and rail-integrated energy procedure to F08. F06 acceptance covers digital and FPGA behavior.

Proposed acceptance entry point (future, unverified): `python tools/env/run.py run -- python dv/flight/check.py --task F06 --output build/flight/F06`. The assigned task supplies its runnable checks and machine-readable evidence, including hardware capture IDs where applicable. Record unavailable physical-device checks in F08. Prototype acceptance uses the capable targets specified above. Record commands, source revision, configuration, measured or estimated numbers and all negative controls in the task report.

## Stop conditions

Do not assume the RP3 has a suitable wake IRQ. Exercise the radio-wake path against its modeled interface. Deployment requires a supported connection and acceptable measured energy in F08.
