# F07 Close FPGA HIL and real peripheral bench tests

## Assignment and inputs

F02–F05; F06 for dormant scenarios. T47 image, application load path, timestamped emulator, real sensors and powered bench fixtures. Estimated effort is 4–7 engineer-days, assuming the named inputs are available.

Read first: [flight plan](../17-flight-firmware.md), [target and test rules](../13-test-environment.md) and [task-specific reference](../../../fpga/nexys-video/README.md). Skills: deadhorse-task-execution and reference-model-testing.

## Scope and deliverables

Connect the PC plant through a timestamped fixture to sensor buses and decode actual output waveforms. Bring up BMI270 breakout, receiver, GPS/compass/barometer, third-UART durable recorder, unloaded servos and prop-off ESCs. Record wiring, voltage, firmware hashes and capability matrix. May change only the assigned application, host/test fixtures and task report relevant to this scope after assignment. Generated traces, maps and logs belong under build/. This brief authorizes no changes to the MCU or historical measurement baselines.

## Acceptance

Replay identical seeded tests on the fast model, RTL and FPGA. Include each flight phase plus dropouts, faults, reset, HIL overrun and storage stalls. Measure pin pulse width, measured outputs vs reference, actual WCET/IRQ load, receiver timeouts and sensor timing. With real BMI270 reads and the recorder attached, repeat the simultaneous F01 load. Record the maximum driver-request-to-SRAM time for a 14-byte payload (<150 µs required), measured SCLK and zero missed control deadlines. Leave the ≥4 MHz clock clause open. Verify 600,000 ordered, CRC-valid 64-byte records from the recorder medium after flush and power-cycle. Distinguish injected sample replay from transactions through the sensor drivers. Reject swapped actuator leads or deliberately skewed capture timestamps.

Proposed acceptance entry point (future, unverified): `python tools/env/run.py run -- python dv/flight/check.py --task F07 --output build/flight/F07`. The assigned task supplies its runnable checks and machine-readable evidence, including hardware capture IDs where applicable. An unavailable physical target remains open. Record commands, source revision, configuration, measured or estimated numbers and all negative controls in the task report.

## Stop conditions

Board JTAG and J13 alone only establish programming/ROM recovery. Leave unavailable header, capture, native USB and real-sensor tests open until physically run.
