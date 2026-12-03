# F07 Verify flight behavior on FPGA with simulated inputs

## Assignment and inputs

F02–F05, plus F06 for dormant scenarios. Use T47, its qualified bench flash, J13 and the independent plant model. Estimated effort is 4–7 engineer-days.

Read first: [flight plan](../17-flight-firmware.md), [target and test rules](../13-test-environment.md) and [task-specific reference](../../../fpga/nexys-video/README.md). Skills: deadhorse-task-execution and reference-model-testing.

## Scope and deliverables

Run the flight firmware on the Nexys Video. Replay seeded plant, receiver and sensor traces over J13 or from a preloaded fixture. For closed-loop HIL, feed the FPGA’s timestamped commands back to the PC plant and use its response to generate the next inputs. Label fixed-trace runs as open-loop replay. Use production RTL bus peers and output pins where board wiring is unavailable. Record each injection point, image identity, timing source and capture route.

## Acceptance

Replay hover, transitions, dropouts, faults, reset, HIL overrun and recorder stalls against the same seeded scenarios on the host, RTL and FPGA as each target permits. Compare all nine commands and decode their PWM/DShot waveforms on a capable target. Measure FPGA deadlines, IRQ load and publication timing. Verify receiver timeouts, sensor driver timing and concurrent bus activity with protocol-level peers. Require zero missed control deadlines and <150 µs from request through final SRAM byte for the 14-byte BMI270 payload. Report SCLK separately and keep the ≥4 MHz clause open. Reuse matching F01 stream and F05 modeled power-loss receipts. A swapped actuator channel and a skewed timestamp must fail their checks.

Proposed acceptance entry point (future, unverified): `python tools/env/run.py run -- python dv/flight/check.py --task F07 --output build/flight/F07`. The assigned task supplies its runnable checks and machine-readable evidence, including hardware capture IDs where applicable. Record unavailable physical-device checks in F08. Prototype acceptance uses the capable targets specified above. Record commands, source revision, configuration, measured or estimated numbers and all negative controls in the task report.

## Stop conditions

Report any FPGA scenario that lacks a usable observation or input path, and run its bus or pin checks on production RTL. F08 owns real sensors, recorder media, actuator hardware and silicon measurements.
