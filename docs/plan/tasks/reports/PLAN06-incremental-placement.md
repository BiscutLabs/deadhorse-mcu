# PLAN06 incremental second global placement

## Outcome

Blocked. D124 diverged at iteration 475. D125 and [D126](#d126-wirelength-feedback-trial) both diverged on region 286. D126 reduced wirelength by 0.30% at the measured overflow crossing. All three fallback databases passed their placement audits.

## What changed

The [step driver](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_incremental_place.py) authenticates the D122 checkpoint and the original step configuration. It checks the native argument list before appending `-incremental`. The step uses the same OpenROAD executable, placement constraints, debug logging and divergence observer as D122.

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

### Saved-run diagnosis and proposed next step

Measured from the archived D124 run on production base `5278190`, using the reader checkout `b652a48`. The native log SHA-256 is `ee5fdf06cc15357d492d70fbfa189c9899b8d9674413dadad5e16f4ce0ee2b2a`. Readback commands in the physical workspace:

```sh
p=build/plan06
log="$p/d124-placement01/place/openroad-globalplacement.log"
sha256sum "$log"
rg '^\s*(0|100|200|470)\s*\|[^|]+\|[^|]+\|\s*[-+0-9.]+%\s*\|[^|]+\|\s*$|GPL-0053|GPL-0089' "$log"
cat "$p/d124-placement01/place/branch.jsonl"
python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); print(len(r["active"]), [a for a in r["active"] if a["name"] in ("Top-level","p06_reset_69")], r["69"][-2:])' "$p/d124-independent-reader01/near.json"
python3 -c 'import json,sys; g=json.load(open(sys.argv[1]))["p06_reset_69"]; print(g["padded_cell_sites"], g["unblocked_sites"])' "$p/d122-seed01/nonusb.json"
```

Between the named ten-iteration samples, the independent reader reconstructed each active region from the six debug fields in roster order. Region 69 reached its lowest recorded overflow of 0.113997 at iteration 261, still above the 0.10 convergence target. The divergence guard compares each region's overflow to its own minimum and compares **whole-chip** half-perimeter wirelength (HPWL) to chip HPWL at that same minimum. At iteration 474 the regional rise was 0.019897, just below the 0.020 threshold. At 475 the rise was 0.026384, the overflow was 0.140380 (below the guard ceiling of 0.20), and chip HPWL was up 20.237% (above the guard threshold of 20%). Independent reconstruction found only region 69 met all three conditions. Its 33 members require 1,254 padded sites in a fence with 4,364 unblocked sites. The saved data gives no reason to enlarge that fence. The branch observer does not measure wirelength attributable to region 69.

| Iteration | Top-level overflow | Whole-chip HPWL (million µm) |
| ---: | ---: | ---: |
| 0 | 0.2299 | 23.887 |
| 100 | 0.8032 | 13.264 |
| 200 | 0.8067 | 12.531 |
| 475 | 0.7057 | 15.263 |

At iteration 1 the congestion estimator requested density 1.3231 in region **200**, exceeding its 0.99 maximum. OpenROAD reverted the inflation and stopped that adjustment. Over the following iterations, the placer shortened nets by drawing cells together faster than it spread them across the available bins. As the density penalty rose, HPWL grew again and overflow fell slowly. At the guard, the top and 264 named groups were still active. Top-level overflow was seven times its 0.10 target. This interpretation follows the aggregate trajectory. The saved log has no intermediate per-net positions for attributing that movement to particular nets.

**Proposal, pending approval.** Use the D124 input checkpoint and arguments, adding only `-init_density_penalty 0.00056` to the second global placement. The pinned default is 0.00008. OpenROAD scales the initial wirelength-to-density gradient ratio by this parameter. The proposed sevenfold increase is an **estimate** from the measured top-level penalty at iteration 200 divided by its initial value, `7.40e-12 / 1.06e-12 ≈ 7`. It tests whether applying more spreading force from the start avoids the early pileup. Compare overflow and HPWL at iterations 100 and 200 to the table. Acceptance still requires normal top-level and regional completion at the existing target and passing the placement audits. No placement was run for this diagnosis. [Pinned initialization](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/gpl/src/nesterovBase.cpp#L2643), [divergence guard](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/gpl/src/nesterovBase.cpp#L3239-L3246)

### D125 initial density penalty trial

D125 ran the second global-placement step from the same D122 database (ODB SHA-256 `8ddb5b37231254273efb86b27e08444f017760ce207a52f60140fc333e64510f`). The preflight verified the original step and printed the D124 arguments with only `-init_density_penalty 0.00056` appended. The two runs' input state files are byte-identical. Measurements below use OpenROAD `dcf36133`, the production mapping from `5278190` and the D125 driver based on `b8b164c`.

```sh
python3 tools/physical/plan06_incremental_place.py preflight --d125
python3 tools/physical/plan06_incremental_place.py execute --d125
rg '^\s*(100|200)\s*\|[^|]+\|[^|]+\|\s*[-+0-9.]+%\s*\|[^|]+\|\s*$' build/plan06/d12{4,5}-placement01/place/openroad-globalplacement.log
```

| Iteration | D124 top overflow | D125 top overflow | Change (D125 − D124) | D124 / D125 chip HPWL (million µm) |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 0.8032 | 0.7763 | −0.0269 | 13.264 / 13.605 |
| 200 | 0.8067 | 0.7445 | −0.0622 | 12.531 / 13.956 |

At iteration 374, top-level overflow was 0.630409 against the 0.10 target. Region 286 triggered GPL-0323 as its overflow rose from 0.141466 to 0.161497 and chip HPWL rose 24.96% from its value at that regional minimum. Only 103 of 365 named regions completed. OpenROAD restored the active regions from the snapshot labelled iteration 4 and exited zero. The convergence check correctly exited 1. Measured run time was 477 s wall clock (21:05:58–21:13:56 PST on November 28) and 455.588 s on the native monotonic timer.

The three existing OpenROAD output audits exited zero on the D125 fallback database. Independent ODB/DEF readback found zero violations across 69,962 fixed instances, 11,940 non-USB fence members, 11,576 reset-distance checks, 5,478 USB fence members and the power connections of 22 macros. The checked ODB SHA-256 is `8358dde7f9480491144bf32d0c67dac75519f42c326878ef5e7432c15e83372b`. These are pre-legalization checks. The run stopped at global placement.

```sh
p=build/plan06
s="$p/d125-placement01/place/state_out.json"
openroad -no_init -python -exit tools/physical/plan06_region75_seed.py verify --seed "$p/d122-seed01/seed.json" --before-legalization --state "$s" --output "$p/d125-region75-audit01"
openroad -no_init -python -exit tools/physical/plan06_round4_seed.py verify --seed "$p/round4-seed01/seed.json" --before-legalization --state "$s" --output "$p/d125-prior-audit01"
openroad -no_init -python -exit tools/physical/plan06_round2_regions.py verify --inputs "$p/round4-input01" --manifest "$p/d122-seed01/nonusb.json" --state "$s" --output "$p/d125-regions-audit01"
```

### Why region 286 stopped D125

Measured with `python3 tools/physical/plan06_density_feedback.py` against both archived native logs, using the D125 checkout `6c9e651` and OpenROAD `dcf36133`. The [reader](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_density_feedback.py) verifies both log digests and matches the debug fields to the named regional samples. The exact D125 rise at the trigger uses the unrounded values in `build/plan06/d125-placement01/place/branch.jsonl`. The guard compares chip-wide HPWL at the current step with chip-wide HPWL at **that region's** lowest tracked overflow. Its other two tests use the region's own overflow. Top-level overflow does not enter the guard for region 286. [Pinned guard](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/gpl/src/nesterovBase.cpp#L3239-L3246)

| Measured at iteration 374 unless indicated | D124 | D125 |
| --- | ---: | ---: |
| Top-level overflow | 0.754593 | 0.630409 |
| Region 286 minimum (iteration) | 0.131406 (99) | 0.141466 (103) |
| Region 286 overflow | 0.162122 | 0.161497 |
| Rise from that minimum | 0.030716 | 0.020032 |
| Chip HPWL growth from that minimum | 3.10% | 24.96% |

The stronger initial density penalty made D125 spread earlier. It reached 0.71 top overflow on the way down at iteration 274, versus 472 for D124, at similar chip HPWL (15.157 versus 15.222 million µm). In D125 chip HPWL passed the 20% guard threshold at iteration 337, when region 286's rise was only 0.012940. The rise was 0.019537 at 373. At 374 it reached 0.020032 while regional overflow remained below 0.20, triggering GPL-0323. D124 never crossed the wirelength threshold for 286 through iteration 475, when region 69 stopped that run. The 286 fence needs 1,260 padded sites out of 4,394 unblocked in the saved seed manifest.

**Proposed next trial, pending approval.** Reuse the D122 input ODB that started D125 and the D125 arguments, adding only `-reference_hpwl 70000000`. This setting scales the **per-iteration change** in chip HPWL when OpenROAD updates the density penalty. In D125 all 174 steps from iterations 201 through 374 increased HPWL. The measured median increase was 34.64 million database units (DBU) per step, versus the pinned reference of 446 million DBU. The measured median penalty multiplier was still 1.00904. [Pinned update rule](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/gpl/src/nesterovBase.cpp#L2892-L2903)

The proposed 70 million DBU is an experimental setting, rounded from twice that median. At the same measured wirelength increase, the **estimated** multiplier is `1.0098^(1 − 34.64/70) = 1.00494`. This lets spreading continue while making the solver back off sooner when it lengthens nets. The rule for shortening nets is independent of this setting. Slower spreading could also stall top-level progress. Compare chip HPWL at the next descending 0.71 overflow crossing against D125, then check whether top-level overflow progresses below D125's 0.630409 at the guard. Acceptance requires normal completion at 0.10 for the top and all named regions, plus the existing output audits. This proposal was evaluated from saved logs and source only.

### D126 wirelength feedback trial

Measured on production mapping `5278190` with OpenROAD `dcf36133` and the D126 driver based on checkout `0bfa12b`. Preflight authenticated the D122 input ODB used by D125 and verified the single added argument `-reference_hpwl 70000000`. Independent log comparison found that every active region matched D125 in all six logged update fields through iteration 127. The first difference was at iteration 128.

| Measured | D125 | D126 |
| --- | ---: | ---: |
| First descending sample at or below 0.71 (iteration) | 0.709931 (274) | 0.709587 (311) |
| Whole-chip HPWL at that sample (million µm) | 15.157035 | 15.111057 |
| Region 286 divergence iteration | 374 | 451 |
| Top-level overflow at divergence (target 0.10) | 0.630409 | 0.630346 |
| Named regions finished | 103 of 365 | 103 of 365 |

D126 accumulated wirelength more slowly. Region 286 crossed the chip wirelength growth threshold at iteration 408, versus 337 in D125. At 451 its regional overflow had risen by 0.020004 from its minimum and chip HPWL had risen by 24.00% from the corresponding reference. The run first went below D125's terminal top-level overflow on that same iteration, by 0.000063. OpenROAD restored active regions to the snapshot labelled iteration 4, exited zero, and the convergence check exited 1. Measured wall time was 556.4 s (22:16:46–22:26:02 PST on November 28), with 524.6 s on the native monotonic timer. The approved trial ended at global placement.

```sh
python3 tools/physical/plan06_incremental_place.py preflight --d126
python3 tools/physical/plan06_incremental_place.py execute --d126
python3 tools/physical/plan06_density_feedback.py
p=build/plan06
s="$p/d126-placement01/place/state_out.json"
openroad -no_init -python -exit tools/physical/plan06_region75_seed.py verify --seed "$p/d122-seed01/seed.json" --before-legalization --state "$s" --output "$p/d126-region75-audit01"
openroad -no_init -python -exit tools/physical/plan06_round4_seed.py verify --seed "$p/round4-seed01/seed.json" --before-legalization --state "$s" --output "$p/d126-prior-audit01"
openroad -no_init -python -exit tools/physical/plan06_round2_regions.py verify --inputs "$p/round4-input01" --manifest "$p/d122-seed01/nonusb.json" --state "$s" --output "$p/d126-regions-audit01"
```

All three pre-legalization output audits exited zero on the fallback ODB, SHA-256 `8a71971e338625d300b4097ce5574dd0b9403c5d865e0886d6e52dec22a69735`. Independent ODB/DEF readback found zero violations across 69,962 fixed placements, 11,940 non-USB fence members, 11,576 reset distances, 5,478 USB fence members and 22 macro power bindings. Receipts are in `build/plan06/d126-independent-reader01/result.json` and `build/plan06/d126-output-review01/result.json`.

## Deviations from the brief

OpenROAD also uses message ID `GPL-0051` to report routability inflation. The original driver's final initialization check treated all occurrences as evidence of quadratic initialization. The corrected read-only check matches the initialization message and iteration records. Two injected initialization markers were both rejected. The frozen driver used for the traversal is preserved alongside the results.

## Open issues

Normal convergence of the second global-placement step remains open. The database written after fallback is available for diagnosis. PLAN06 remains blocked before CTS, routing and signoff.
