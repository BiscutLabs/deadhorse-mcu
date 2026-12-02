# PLAN06 region 75 placement trial

## Outcome

Blocked. Fixing region 75 cleared the previous stopping point. Global placement stopped ten iterations later when region 324 triggered the same divergence guard. OpenROAD produced no placed database.

## What changed

The [site manifest](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_region75_sites.tsv) identifies the approved coordinates, orientations and rows for reset leaf `i_chip_core.soc.reset_leaf_copy_166` and its 32 sinks. The [seed tool](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_region75_seed.py) locks these cells at those sites and removes their region from the optimizer. It continues to audit the original fence boundary and maximum reset distance. The [placement driver](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_region75_place.py) loads the D119 configuration and admits one execution after independent review and a preflight that stops before solver entry. D120's read-only observer records the region if the original divergence check fires.

## Checks run

Production design and pinned physical flow from base `a298611`, OpenROAD `dcf36133`. Native working directory is `/work`, with the project physical devshell on PATH.

```sh
p=build/plan06
h=2cfe43977b34489726d961b121f03e8bdc9e97e903d2fc2d5c88bcbd7554a408
openroad -exit -python tools/physical/plan06_region75_seed.py prepare --output "$p/d122-seed01"
openroad -exit -python tools/physical/plan06_region75_seed.py verify --seed "$p/d122-seed01/seed.json" --state "$p/d122-seed01/state_out.json" --output "$p/d122-input75-check01"
openroad -exit -python tools/physical/plan06_round4_seed.py verify --seed "$p/round4-seed01/seed.json" --state "$p/d122-seed01/state_out.json" --before-legalization --output "$p/d122-input-prior-check01"
openroad -exit -python tools/physical/plan06_round2_regions.py verify --inputs "$p/round4-input01" --state "$p/d122-seed01/state_out.json" --manifest "$p/d122-seed01/nonusb.json" --output "$p/d122-input-regions-check01"
python3 tools/physical/plan06_region75_place.py preflight --review-sha256 "$h" --output "$p/d122-preflight01"
python3 tools/physical/plan06_region75_place.py execute --review-sha256 "$h" --output "$p/d122-place01"
python3 tools/physical/plan06_gpl_decode.py "$p/d122-place01/place/openroad-globalplacement.log" --output "$p/d122-place01/decoded.json"
```

Input audits passed for the 33 cells, the seven previously fixed cells, 364 other non-USB fences, the 5,478-member USB fence and all 22 macro power connections. Independent readback checked the DEF and ODB, 460,384 signal pins and 685,368 power/ground pins. Moving a cell by one site failed the position check. A mismatched independent-review hash stopped the driver before placement. Preflight took a measured 2.119 s and confirmed the exact archived D119 arguments.

During placement, read-only STA attempted recovery and removal checks on the original D119 checkpoint at SS and on the fixed-site D122 input at FF. Both used the inherited functional SDC and placement-estimated RC. The commands below ran in parallel with placement. They reached the six-minute cap with zero endpoint slacks reported. The FF endpoint-only query still computed whole-design arrivals. The original and seeded inputs therefore have no measured slack comparison for the 32 sinks, including the eight on `_1741_`.

```sh
openroad -no_init -threads 2 -exit build/plan06/d122-region75-timing01/parent-ss/screen.tcl
openroad -no_init -threads 2 -exit build/plan06/d122-region75-timing02/seed-ff/screen.tcl
```

The SS wall guard recorded 360.84 s and the FF process reached its 360 s timeout. The inputs, Tcl and log hashes are preserved in `build/plan06/d122-region75-timing-summary01/result.json` (SHA-256 `148c7ece3f5e66672973a7dda9ee91b2359725e0de84e6252614122e7dfa1057`).

The placement command exited 1 with one `GPL-0323` warning followed by `GPL-0307`. The debugger read the native branch at iteration 593. The independent log decoder returned the same single region, `p06_reset_324`, across 366 initialized regions. The original map identifies its leaf as `i_chip_core.soc.reset_leaf_copy_70`, with 32 reset sinks. Region 75 was absent from the solver roster as intended. The step wrote neither an output ODB nor a successful state, so the post-placement geometry and timing checks have no input. Four decoder regression tests passed in 0.022 s.

## Numbers

The input ODB changed from SHA-256 `5d9b49dafe2d40b66f9adf9561983b332c74da5a9bb74a93066e016b43d8434c` to `8ddb5b37231254273efb86b27e08444f017760ce207a52f60140fc333e64510f`. The reviewed input checkpoint and independent readback receipts are `build/plan06/d122-seed01/seed.json` and `build/plan06/d122-review01/result.json`.

The seed receipt binds the exact script bytes used in the native environment. To verify this archived seed on a fresh LF checkout, materialize the same seed script with CRLF line endings. Its measured raw SHA-256 was `85e33ed2ab089c856b7b36f5ec3debff2638cc31073cd30ee26939f577f57fef`. The LF Git blob has SHA-256 `c0049543b4d25d17b81bfb6ab4d99711c4f22c2be73d45522fe5a84ac4eb4052`.

Measured on the two input ODBs with neighboring cells held fixed, the total pin-center half-perimeter wirelength (HPWL) of the 73 incident signal nets changed from 72,471.941 to 72,150.0565 µm. The longest leaf-to-sink Manhattan distance in the seed is 73.920 µm, within the original 198.800 µm limit. Of the four buffered reset branches, `_1741_` grew from 29.354 to 60.9925 µm. These geometric measurements use 2,000 database units per µm.

Measured by the native observer and decoder, against the [D119 control replay](PLAN06-placement-replay.md). Each column uses the minimum of the region that triggered in that run.

| Measurement | D119 | D122 |
| --- | ---: | ---: |
| Triggering region | 75 | 324 |
| Iteration at minimum → warning | 487 → 583 | 498 → 593 |
| Regional overflow at minimum → warning | 11.49523% → 16.54865% | 10.89703% → 16.85283% |
| Whole-chip HPWL at minimum → warning, µm | 14,548,468.0195 → 17,479,036.677 | 14,827,202.9685 → 17,821,431.3435 |
| Calculated HPWL rise against solver's stored reference | 20.14349% | 20.19416% |

The D122 regional overflow rose by 5.95581 percentage points. OpenROAD compared the wirelength against its single-precision reference, 14,827,202.560 µm. The HPWL in the table uses the integer samples. The global-placement guard fired just above its 20% wirelength threshold in both runs. These observations locate the trigger but cannot attribute chip-wide wirelength growth to either fence.

The single traversal ran from 18:23:44 to 18:39:08 PST on November 28, 2026 (15 min 24 s by the timestamps, 875.413 s on the native monotonic timer). The raw placement log SHA-256 is `ece1b1f65525894a29f0ca3c6cb349adc8556b0656057b4f33f279ecc18ff7f4`. The debugger event SHA-256 is `ead6b3347c2e1ee9535fa8c6f3de5f2bf51c5842ce6b880c8c6985dc5f979a2e`. Run and independent reconstruction receipts are in `build/plan06/d122-place01/` and `build/plan06/d122-observer-review01/`.

## Deviations from the brief

D122 authorizes one additional global-placement step. The existing synthesis, floorplan, power grid, USB placement, solver settings and timing constraints were reused.

## Open issues

CTS, reset timing with propagated clocks, routing, extraction, signoff and routed package tests remain open. The independent [GF180 simulator qualification](PLAN06-cvc.md) is blocked on the production mux model. USB timing, reset recovery and placement remain deferred.
