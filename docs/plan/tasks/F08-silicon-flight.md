# F08 Qualify silicon and expand the flight envelope

## Assignment and inputs

F01–F07, packaged physical signoff, qualified carrier, FW8 and flight authority approval. No flight operation is authorized by this brief alone. Estimated effort is 3–6 engineer-days with the named inputs, plus calendar time for site and weather windows.

Read first: [flight plan](../17-flight-firmware.md), [target and test rules](../13-test-environment.md) and [task-specific reference](../01-product-definition.md). Skills: deadhorse-task-execution and reference-model-testing.

## Scope and deliverables

Run the same scenarios on silicon. Characterize clocks, pads, brownout, rail current, thermal limits, power-loss recovery and real receiver/servo behavior. Produce the site-specific release checklist, pilot/observer responsibilities, abort criteria and traceable sortie records. May change only the assigned application, host/test fixtures and task report relevant to this scope after assignment. Generated traces, maps and logs belong under build/. This brief authorizes no changes to the MCU or historical measurement baselines.

## Acceptance

Require positive margin for WCET/RAM, valid durable logs, safe shutdown, calibrated channels and independent review for ground release. Progress prop-off → restrained powered/tethered → free hover/landing → incremental transition, forward flight and back-transition. Each stage needs preceding logs and agreed numerical envelope/entry criteria, staged pilot abort and signed go/no-go. Reproduce safety failures on RTL or the rig; capture wind and reserve at each step.

Proposed acceptance entry point (future, unverified): `python tools/env/run.py run -- python dv/flight/check.py --task F08 --output build/flight/F08`. The assigned task supplies its runnable checks and machine-readable evidence, including hardware capture IDs where applicable. An unavailable physical target remains open. Record commands, source revision, configuration, measured or estimated numbers and all negative controls in the task report.

## Stop conditions

Stop on boundary breach, unexpected command, watchdog/brownout, lost telemetry, unbounded estimator error or unapproved weather/site condition. Resume only after review and replay.
