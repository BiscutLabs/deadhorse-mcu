# F05 Qualify failsafes, calibration and recovery

## Assignment and inputs

F01, F03, F04; decisions FW4/FW11/FW12; production ROM, approved FW9 third-UART recorder path, modeled recorder medium and simulated voltage traces. Estimated effort is 4–7 engineer-days, assuming the named inputs are available.

Read first: [flight plan](../17-flight-firmware.md), [target and test rules](../13-test-environment.md) and [task-specific reference](../../spec/boot-rom-proposal.md). Skills: deadhorse-task-execution and reference-model-testing.

## Scope and deliverables

Deliver mode/arming policy, failsafe ladder, watchdog progress policy, calibration and telemetry, portable binary log schema, parameter journal and boot/update integration. Keep ROM slot geometry, held-lite ownership and generation semantics intact. May change only the assigned application, host/test fixtures and task report relevant to this scope after assignment. Generated traces, maps and logs belong under build/. This brief authorizes no changes to the MCU or historical measurement baselines.

## Acceptance

Verify stationary gyro bias, multi-orientation accelerometer scale, magnetic distortion and signed axes against independent references. Verify disarmed ESC/servo endpoints and command direction using decoded timer outputs, then simulate a power cycle, read back, and restore the previous valid calibration after a torn save. Exercise disarmed USB CDC or UART configuration with modeled traffic. Use CRC-checked traces for RC loss, fence breach, missing voltage, GNSS loss, watchdog expiry in each core and brownout during publish. Exhaust power cuts across parameter writes and inactive slot updates. Verify golden fallback, recovery, warm-match/reload/fail-closed, pad disable and no stale output. Record maximum restart/outage and actuator response. Run the third-UART recorder at 64,000 payload bytes/s for 600 s under flight load. Verify zero missed deadlines. Use an independent recorder model with volatile buffers and a committed store. After flush, simulate a power cut that discards volatile state and read back all 600,000 records in sequence with valid CRCs. Cut power before flush in a separate run and verify the previously committed prefix survives. Reuse the F01 wire capture when its firmware and workload still match. F08 repeats the persistence checks on the actual medium. Deliberately corrupt log, journal and warm image.

Proposed acceptance entry point (future, unverified): `python tools/env/run.py run -- python dv/flight/check.py --task F05 --output build/flight/F05`. The assigned task supplies its runnable checks and machine-readable evidence, including hardware capture IDs where applicable. Record unavailable physical-device checks in F08. Prototype acceptance uses the capable targets specified above. Record commands, source revision, configuration, measured or estimated numbers and all negative controls in the task report.

## Stop conditions

Flight waits for approved containment/outage policy, a qualified durable sink and a safe measured battery source.
