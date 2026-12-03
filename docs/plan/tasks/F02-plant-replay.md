# F02 Build the independent Stallion model and replay suite

## Assignment and inputs

F01 resource proof first for firmware work; plant characterization may be planned independently. FW6 chooses the model. Estimated effort is 4–7 engineer-days, assuming the named inputs are available.

Read first: [flight plan](../17-flight-firmware.md), [target and test rules](../13-test-environment.md) and [task-specific reference](../13-test-environment.md). Skills: deadhorse-task-execution and reference-model-testing.

## Scope and deliverables

Pin the host solver and construct an original 6-DOF aircraft model. Record the source, units, axes, confidence and fit/hold-out split for mass, inertia, CG, thrust, wind, servo lag and aerodynamic force/moment coefficients. Produce seeded digital sensor encoders and an independent nine-output decoder. May change only the assigned application, host/test fixtures and task report relevant to this scope after assignment. Generated traces, maps and logs belong under build/. This brief authorizes no changes to the MCU or historical measurement baselines.

## Acceptance

Run hover equilibrium, thrust-axis and moment signs, step/impulse response and smaller-timestep convergence. Use held-out rig/flight data where available and carry uncertainty where measurements are missing. Reproduce identical scenario stimuli across target adapters. Detect swapped rotor position, inverted V-tail channel and delayed sensor time. Cover forward/back transition, wind, RC loss, sensor faults and jammed tilt.

Proposed acceptance entry point (future, unverified): `python tools/env/run.py run -- python dv/flight/check.py --task F02 --output build/flight/F02`. The assigned task supplies its runnable checks and machine-readable evidence, including hardware capture IDs where applicable. Record unavailable physical-device checks in F08. Prototype acceptance uses the capable targets specified above. Record commands, source revision, configuration, measured or estimated numbers and all negative controls in the task report.

## Stop conditions

Unvalidated aerodynamic or stall envelopes block expansion into flight. A fitted data set alone cannot serve as the independent validation set.
