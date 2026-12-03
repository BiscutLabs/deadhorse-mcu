# F08 Qualify silicon and expand the flight envelope

## Assignment and inputs

F01–F07 provide the digital evidence. Real-device bench work may start on the FPGA as equipment arrives. Silicon characterization requires packaged parts and a qualified carrier. Powered flight also requires FW8 and flight authority approval. Estimated effort is 3–6 engineer-days with the named inputs, plus calendar time for site and weather windows.

Read first: [flight plan](../17-flight-firmware.md), [target and test rules](../13-test-environment.md) and [task-specific reference](../01-product-definition.md). Skills: deadhorse-task-execution and reference-model-testing.

## Scope and deliverables

Run the same scenarios on silicon. Characterize clocks, pads, brownout, rail current, thermal limits, power-loss recovery and real receiver/servo behavior. Produce the site-specific release checklist, pilot/observer responsibilities, abort criteria and traceable sortie records. May change only the assigned application, host/test fixtures and task report relevant to this scope after assignment. Generated traces, maps and logs belong under build/. This brief authorizes no changes to the MCU or historical measurement baselines.

## Acceptance

With a suitable device adapter, check native USB CDC enumeration and the disarmed configuration path on the physical bench. Verify sensor identity, axes and data-ready timing, receiver loss, battery calibration, servo endpoints/direction, PWM waveforms, motor order and output inhibit with propellers removed. Run real BMI270 DMA, CRSF/GPS RX, control and third-UART recording together for 600 s. Require zero missed deadlines, <150 µs through final SRAM byte for the 14-byte payload, and separate SCLK reporting. Flush and power-cycle the recorder, then verify 600,000 ordered, CRC-valid 64-byte records from its medium. Cut power in a separate run and verify the committed prefix. Record the hardware used.

Require positive margin for WCET/RAM, valid durable logs, safe shutdown, calibrated channels and independent review for ground release. Progress prop-off → restrained powered/tethered → free hover/landing → incremental transition, forward flight and back-transition. Each stage needs preceding logs and agreed numerical envelope/entry criteria, staged pilot abort and signed go/no-go. Reproduce safety failures on RTL or the rig and capture wind and reserve at each step.

Proposed acceptance entry point (future, unverified): `python tools/env/run.py run -- python dv/flight/check.py --task F08 --output build/flight/F08`. The assigned task supplies its runnable checks and machine-readable evidence, including hardware capture IDs where applicable. An unavailable physical target remains open. Record commands, source revision, configuration, measured or estimated numbers and all negative controls in the task report.

## Stop conditions

Stop on boundary breach, unexpected command, watchdog/brownout, lost telemetry, unbounded estimator error or unapproved weather/site condition. Resume only after review and replay.
