# F04 Qualify estimation, control and nine outputs

## Assignment and inputs

F01–F03; FW2/FW3/FW7 selected. Inputs are timestamped body-frame samples, pilot intent and validity. Estimated effort is 6–10 engineer-days, assuming the named inputs are available.

Read first: [flight plan](../17-flight-firmware.md), [target and test rules](../13-test-environment.md) and [task-specific reference](../../../sw/flight/loop-measurement/README.md). Skills: deadhorse-task-execution and reference-model-testing.

## Scope and deliverables

Implement the selected estimator, cascaded controllers, navigation and transition state machine plus calibrated mixer. Define signed channel allocation and rollback on invalid data. Measure per-bank adoption, software epoch and output skew. Keep production logic unchanged. May change only the assigned application, host/test fixtures and task report relevant to this scope after assignment. Generated traces, maps and logs belong under build/. This brief authorizes no changes to the MCU or historical measurement baselines.

## Acceptance

Compare finite precision to independent high-precision reference at limits, biases and saturation. Freeze numeric/flight tolerances first. In SIL, test wind and uncertain airspeed, back-transition and stale GPS. On RTL measure per-mode worst time, no integrator windup or stale partial publication. Decode all nine production timer outputs at RTL pins or through an FPGA capture fixture. Verify PWM 1–2 ms/50–333 Hz/≤1 µs resolution and R-CTL-5 tolerance; DShot300 requires bit waveform and CRC evidence if selected. Inject mixer sign fault and mixed epochs.

Proposed acceptance entry point (future, unverified): `python tools/env/run.py run -- python dv/flight/check.py --task F04 --output build/flight/F04`. The assigned task supplies its runnable checks and machine-readable evidence, including hardware capture IDs where applicable. Record unavailable physical-device checks in F08. Prototype acceptance uses the capable targets specified above. Record commands, source revision, configuration, measured or estimated numbers and all negative controls in the task report.

## Stop conditions

Block powered tests for unqualified authority, sign, timing, estimator uncertainty or actuator behavior. Get approval before considering a higher-cost estimator.
