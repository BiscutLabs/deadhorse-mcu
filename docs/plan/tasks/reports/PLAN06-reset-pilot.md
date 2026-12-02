# PLAN06 reset fence placement pilot (D127)

## Outcome

Blocked at global placement. Retiring 40 fences reduced chip wirelength at matched overflow by 3.02%. Region 165 then triggered divergence with top-level overflow 0.669682, above the 0.10 target. The placement audits passed on the restored database.

## What changed

The [checkpoint builder](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_reset_pilot.py) starts from D122 and applies the [reviewed 40-group candidate](PLAN06-reset-site-feasibility.md). It verifies the full output DEF against the original with exactly the approved edits. The [placement driver](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_incremental_place.py) binds execution to the independent seed receipt, the unchanged D126 solver argument list and the preflight receipt.

## Checks run

Measured from checkout `93fca50`, production mapping `5278190`, with OpenROAD `dcf36133` in the pinned physical environment:

```sh
p=build/plan06
openroad -no_init -python -exit tools/physical/plan06_reset_pilot.py prepare
openroad -no_init -python -exit tools/physical/plan06_reset_pilot.py verify --state "$p/d127-seed01/state_out.json"
python3 tools/physical/plan06_incremental_place.py preflight --d127
python3 tools/physical/plan06_incremental_place.py execute --d127
```

The derived ODB SHA-256 is `6dd2a25d99cfa5efae7e4a2ce10407b1cbbddcd8fc1427d5f4692a6d444fc555`. Independent ODB/DEF readback and full DEF comparison verified that only 1,318 cell placements and 40 region/group pairs changed. The source netlists, SDC and inherited metrics matched. The 1,278 retired leaf-to-sink distances satisfied their original bounds. Row, orientation, padding, M1 supply rail and previous lock checks passed. The preflight intercepted the native solver command before dispatch and verified an exact match to D126.

The audit commands below use `s="$p/d127-seed01/state_out.json"` and `phase=seed` for the checkpoint. For a placement database they use `s="$p/d127-placement01/place/state_out.json"` and `phase=out`.

```sh
openroad -no_init -python -exit tools/physical/plan06_reset_pilot.py verify --state "$s"
openroad -no_init -python -exit tools/physical/plan06_region75_seed.py verify --seed "$p/d122-seed01/seed.json" --before-legalization --state "$s" --output "$p/d127-${phase}-region7501"
openroad -no_init -python -exit tools/physical/plan06_round4_seed.py verify --seed "$p/round4-seed01/seed.json" --before-legalization --state "$s" --output "$p/d127-${phase}-prior01"
openroad -no_init -python -exit tools/physical/plan06_round2_regions.py verify --inputs "$p/round4-input01" --manifest "$p/d127-seed01/nonusb.json" --state "$s" --output "$p/d127-${phase}-regions01"
```

## Numbers

Measured from the native OpenROAD logs. HPWL is the whole-chip half-perimeter wirelength at the first sample on the descent through top-level overflow 0.71. The D122 seed and both derived placements use 2,000 database units per µm.

| Measurement | D125 | D126 | D127 |
| --- | ---: | ---: | ---: |
| Iteration at crossing | 274 | 311 | 458 |
| Top-level overflow at crossing | 0.709931 | 0.709587 | 0.709823 |
| HPWL at crossing (million µm) | 15.157035 | 15.111057 | 14.654307 |
| Iteration and region at divergence | 374 / 286 | 451 / 286 | 550 / 165 |
| Top-level overflow at divergence | 0.630409 | 0.630346 | 0.669682 |
| Named regions finished / present | 103 / 365 | 103 / 365 | 95 / 325 |

The D127 crossing used 3.02% less wirelength than D126 and took 147 more iterations. The solver's initial default-region utilization fell from 55.400% to 52.324%. Congestion-driven inflation encountered the maximum density in region 228 (1.0154 requested against 0.99); D126 encountered it in region 200. This event ends the inflation adjustment. The global placement solver continues separately.

On the same 325 surviving named groups, D126 finished 91 and D127 finished 95. The independent reader and native observer identified region 165 at iteration 550. Its overflow rose from 0.117425 to 0.180346. Chip HPWL rose from 26,147,457,024 DBU at that region's stored minimum to 31,385,090,132 DBU. Top-level overflow on descent never reached the 0.630346 that D126 reached. The placer restored still-active regions from snapshot label 3 and exited zero. The convergence check exited 1. Measured time was 594.2 s wall clock (07:27:12–07:37:06 PST on November 29) and 571.7 s on the native monotonic timer. Readback command: `python3 scratch/plan06_pilot_overflow.py d125 d126 d127`; independent trajectory receipt: `build/plan06/d127-independent-reader01/result.json`.

All four checks shown above exited zero on both the seed and the fallback database. Independent output readback also verified all 71,280 fixed placements, 11,576 active and retired reset distances, 5,478 USB members and 22 macro rail bindings, with zero violations. The receipt is `build/plan06/d127-output-review01/result.json`. The output ODB SHA-256 is `6da1affd40c0a70eea9cc2e0ec5d389edba850ee7c95c4865269ec8e7ead4800`.

## Deviations from the brief

The trial ended with the authorized placement step and output audits.

## Open issues

PLAN06 still needs normal top-level and regional convergence before CTS and routing. Group 345's projected reset-branch growth remains a later timing check. USB timing and placement optimization remain deferred.
