# PLAN06 Round 4

## Outcome

Blocked at the second global placement step, where OpenROAD returned `GPL-0307`. The seven-cell fix cleared the original failure and produced a reusable preliminary placement. Both authorized traversals have been used.

## What changed

The [seed tool](../../../../tools/physical/plan06_round4_seed.py) locked the two reset leaves and five sinks from regions `p06_reset_365` and `p06_reset_366` to legal row sites. It removed those two regions from density optimization. The [flow driver](../../../../tools/physical/plan06_round2_flow.py) authenticated the saved mapping, inherited netlists, SDC and independent review before resuming at `OpenROAD.GlobalPlacementSkipIO`. Each placement audit still checks both original distance limits. The USB placement group and the other non-USB regions retain their original constraints.

## Checks run

- Native `openroad -python -exit tools/physical/plan06_round4_seed.py prepare --state build/plan06/round2-run01/groups/state_out.json --output build/plan06/round4-seed01` passed. Read-only `verify` reopened the saved database. Independent comparison of the original and seeded ODB and DEF verified unchanged masters, net connectivity, other placements and fences.
- The independent restart check rejected five modified bindings, including a changed inherited SDC digest. The overlap control accepted an overlapping movable neighbor only during continuous global placement. It rejected a collision with a fixed obstacle in both modes.
- The native execution command was `python3 tools/physical/plan06_round2_flow.py --inputs build/plan06/round4-input01 --output build/plan06/round4-run01 --gate build/plan06/round1-gate01.json --physical-review build/plan06/round1-combined-review.json --round4-seed build/plan06/round4-seed01 --restart-review build/plan06/round4-independent01/result.json --execute`. The base is commit `2305121`; independent receipt `658ec6bc3155adc5be1589b881b4dcd621c1daeabffba193b837650f25e13954` binds the exact script bytes and native input views.
- The preliminary placement and DEF-template steps produced checkpoints. Routability-driven `OpenROAD.GlobalPlacement` exited 2. Its log reported divergence in two unnamed regions as placement density overflow rose from its minimum and half-perimeter wirelength worsened. The last two region names printed were completions. The log does not identify the diverging regions.
- On the completed preliminary ODB (`5d9b49da…434c`), read-only `plan06_round2_regions.py verify` and `plan06_round4_seed.py verify --before-legalization` both passed. All 11,608 movable reset sinks met their original fence and distance limits. The seven fixed cells kept their sites and the USB group retained its membership. Receipts are in `build/plan06/round4-stopped-{groups,seed}01`.

## Numbers

Measured on the saved seed by the native commands above. Cell distances are center-to-center Manhattan distances. Limits come from the frozen Round 2 placement manifest.

| Original group | Fixed members | Worst distance | Original limit |
| --- | ---: | ---: | ---: |
| 365 | 4 | 15.68 µm | 69.44 µm |
| 366 | 3 | 7.84 µm | 59.92 µm |

Independent ODB comparison counted 205,733 other instances, 136,115 nets, 365 remaining non-USB fences and 5,478 members of the USB fence. The seed preparation took 2.38 s. The execution receipt recorded **20:54:33–20:57:43 UTC** on 2026-11-28 and **182.96 s** on the runner's monotonic timer. The read-only placement monitor collected per-region convergence records while OpenROAD ran.

| Measurement | Round 2 | Round 4 |
| --- | --- | --- |
| Preliminary placement | Invalid gradient, `GPL-0305`, after iteration 680 | Finished at iteration 478 |
| Routability-driven placement | Unreached | `GPL-0307`; last region completions printed at iteration 232 |
| Logic area and count | 3.500995 mm², 135,818 cells at PDN | 3.500995 mm², 135,818 cells at preliminary placement |
| Capacitance / slew / fanout violations, SS | 6 / 30,911 / 43 at PDN, no layout wire model | 6 / 39,338 / 43, estimated placement parasitics |
| Capacitance / slew / fanout violations, FF | 6 / 20,507 / 43 at PDN, no layout wire model | 6 / 20,938 / 43, estimated placement parasitics |

The area and electrical counts for Round 4 were measured with `openroad -no_init -threads 2 -exit build/plan06/round4-partial-rc01/<corner>/partial.tcl` against the saved preliminary ODB. The SS and FF checks took 7.63 and 7.70 s. The two columns use different wire models. Neither provides post-CTS or routed slack. The placer logged a half-perimeter wirelength of 16,510,270 µm at iteration 232, up from 13,004,630 µm in the periodic sample at iteration 140. These are optimizer diagnostics; router congestion and overflow remain unmeasured.

## Deviations from the brief

Round 2 supplied the floorplan, pad ring, macros and PDN. Round 4 reused the mapped design and skipped emission and synthesis.

There is no legalized or post-CTS area, setup/hold/recovery/removal result, extracted electrical result, detailed-route/DRC/LVS/antenna count, GDS, SPEF, or SS/FF SDF from this run. Round 3 package simulations and the extracted sleep-current estimate remain open. The previous incomplete TT current estimate and the separate simulator timing-arc qualification issue are documented in [Round 2](PLAN06-round2.md).

## Open issues

- Continuing physical work needs approval for a third traversal. The last valid input to routability-driven placement is `round4-input01/runs/place/02-odb-applydeftemplate/state_out.json`. The pinned tool suggests reducing `max_phi_cof`, the upper density-penalty update coefficient. That is an untested candidate. Retain the frozen reset limits and USB region.
- The two prior non-USB BIST removal misses still lack a new measurement. For USB, retain the last measured values in [Round 0](PLAN06-round0.md); data timing, reset recovery and placement remain deferred. S1/Q16 performance and T37 scan scope remain user decisions. Analog electrical qualification, the complete oscillator shutdown composition and previously deferred formal items retain their earlier status.
