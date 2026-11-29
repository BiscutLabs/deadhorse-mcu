# PLAN06 incremental second global placement

## Outcome

Blocked. The incremental run diverged at iteration 475. OpenROAD restored the still-active regions from the snapshot labelled iteration 3, then wrote a database that passed all placement audits.

## What changed

The [step driver](../../../../tools/physical/plan06_incremental_place.py) authenticates the D122 checkpoint and the original step configuration. It checks the native argument list before appending `-incremental`. The step uses the same OpenROAD executable, placement constraints, debug logging and divergence observer as D122.

## Checks run

Production base `5278190`, OpenROAD `dcf36133`, in the pinned physical devshell. Preflight stopped before entering the solver. Execution used the same seed and arguments.

```sh
python3 tools/physical/plan06_incremental_place.py preflight
python3 tools/physical/plan06_incremental_place.py execute
```

```text
PLAN06_REPLAY_ARGV -density 0.35 -routability_driven -max_phi_coef 1.02 -pad_right 0 -pad_left 0 -init_wirelength_coef 0.25 -incremental
[INFO GPL-0154] Identified 135778 placed instances
[INFO GPL-0155] Identified 0 not placed instances
[WARNING GPL-0323] Divergence detected between consecutive iterations
[WARNING GPL-0998] Divergence detected, reverting to snapshot with min hpwl.
[WARNING GPL-0999] Revert to iter:    3 overflow: 0.222 HPWL: 47384264307
```

OpenROAD exited zero and wrote an ODB and DEF after fallback. Already-converged regions kept their positions. OpenROAD reports the snapshot with a one-based iteration label of 3 (zero-based frame 2). Its logged HPWL belongs to the saved snapshot. The convergence check failed. Only 101 of 365 named regions reported completion and the top-level region did not finish. The independent observer identified `p06_reset_69` at the divergence check. Its overflow had risen from 0.1140 to 0.1404 while chip HPWL was 20.24% above the reference at that region's minimum overflow. Region 324, the D122 trigger, finished at iteration zero.

All three existing output audit commands exited zero. The fixed-site checks used their pre-legalization mode for this global-placement output.

```sh
p=build/plan06
s="$p/d124-placement01/place/state_out.json"
openroad -no_init -python -exit tools/physical/plan06_region75_seed.py verify --seed "$p/d122-seed01/seed.json" --before-legalization --state "$s" --output "$p/d124-region75-audit01"
openroad -no_init -python -exit tools/physical/plan06_round4_seed.py verify --seed "$p/round4-seed01/seed.json" --before-legalization --state "$s" --output "$p/d124-prior-audit01"
openroad -no_init -python -exit tools/physical/plan06_round2_regions.py verify --inputs "$p/round4-input01" --manifest "$p/d122-seed01/nonusb.json" --state "$s" --output "$p/d124-regions-audit01"
```

Independent ODB/DEF readback found zero violations. It verified the identities, positions and statuses of 69,962 fixed instances, including the 40 approved lock sites. It checked all 11,940 members of the 364 active non-USB fences, all 11,576 active leaf-to-sink distance limits, all 5,478 USB fence members and both power connections on each of 22 macros. The audit receipt is `build/plan06/d124-output-review01/result.json`. The output ODB SHA-256 is `a8c56b5889823bf979e9fdceb28c6d05d49e611cf07daf4a9517be9b8ff59ca9`.

## Numbers

Measured by the commands above and compared with the saved native D122 log. Top-level overflow at iteration zero fell from 0.9588 to 0.2299. Region 324 started at 0.0951, versus 0.2508 in D122. The preflight took 2.119 seconds.

The single placement execution ran from 20:33:30 to 20:43:24 PST on November 28, 2026 (9 min 54 s wall time, 565.148 s on the native monotonic timer). OpenROAD made two routability passes and reported that the congestion target was unreached. No downstream physical stage ran.

## Deviations from the brief

OpenROAD also uses message ID `GPL-0051` to report routability inflation. The original driver's final initialization check treated all occurrences as evidence of quadratic initialization. The corrected read-only check matches the initialization message and iteration records. Two injected initialization markers were both rejected. The frozen driver used for the traversal is preserved alongside the results.

## Open issues

Normal convergence of the second global-placement step remains open. The database written after fallback is available for diagnosis. PLAN06 remains blocked before CTS, routing and signoff.
