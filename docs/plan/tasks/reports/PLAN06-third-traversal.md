# PLAN06 third physical traversal

## Outcome

Blocked. Routability-driven global placement again stopped with `GPL-0307`. All three authorized traversals have been used.

## What changed

The [flow driver](../../../../tools/physical/plan06_round2_flow.py) sets `PL_MAX_PHI_COEFFICIENT` to **1.02** for the single failing step. The pinned OpenROAD default is **1.05**. The selected value is an experimental setting. It limits how rapidly the optimizer can increase its density penalty. The input ODB, reset and USB regions, cell placement, timing constraints and configuration for later stages are inherited from the reviewed Round 4 run.

## Checks run

The native command on base `0e68acd` was:

```sh
python3 tools/physical/plan06_round2_flow.py \
  --inputs build/plan06/third-input01 --output build/plan06/third-run01 \
  --gate build/plan06/round1-gate01.json --physical-review build/plan06/round1-combined-review.json \
  --round4-seed build/plan06/round4-seed01 --restart-review build/plan06/round4-independent01/result.json \
  --third-review build/plan06/third-review01/result.json --execute
```

The dry review compared all six checkpoint views and checked that the saved state exactly matched the failed step's input. It checked that every later physical stage returns to the base config and that six altered restart bindings were rejected. The prior failure and preliminary placement measurements are in [Round 4](PLAN06-round4.md).

The [argument check](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_phi.py) replayed the pinned LibreLane Tcl and OpenROAD option parser up to the solver boundary. The live command then confirmed the same change. The tool versions were LibreLane 3.1.0.dev3 and OpenROAD `dcf36133a369abc8f3c5e5738cd4d82e4903c0e0`. The independent review receipt SHA-256 is `930fc7385cdea68898b7fb30063e94cdf34ce13ca2db5ac19fcf8b08f1f40c5d`.

```text
+ global_placement -density 0.35 -routability_driven -max_phi_coef 1.02 -pad_right 0 -pad_left 0 -init_wirelength_coef 0.25
Divergence occured in 1 regions.
[ERROR GPL-0307] RePlAce divergence detected: Current overflow is low and increasing relative to minimum,and the HPWL has significantly worsened. Consider re-running with a smaller max_phi_cof value.
```

## Numbers

Measured by the command above, using the two OpenROAD placement logs. HPWL is half-perimeter wirelength. These are samples from an optimizer that did not complete.

| Measurement | Round 4, default 1.05 | Third traversal, 1.02 |
| --- | ---: | ---: |
| HPWL at iteration 230 | 16,345,090 µm | 12,781,110 µm |
| Last printed region completion, iteration | 232 | 582 |
| HPWL at that completion | 16,510,270 µm | 17,443,350 µm |
| Regions reporting successful completion | 23 | 22 |
| Regions reported diverging | 2 | 1 |

The placement command returned exit 2 after a measured **164.11 s** on its monotonic timer. The UTC start/end stamps were 21:36:12 and 21:39:08 on 2026-11-28. The independent monitor captured per-region convergence during that interval. The failed step wrote no output ODB. Preliminary logic area remains the previously measured 3.500995 mm². CTS area, per-corner timing, routed electrical and congestion results, DRC/LVS/antenna, extracted sleep current, SDF package tests and GDS remain unavailable.

## Deviations from the brief

D119 authorizes one additional traversal. This restart uses the existing mapping, PDN and preliminary placement.

## Open issues

USB timing and placement remain deferred. S1/Q16 performance and the T37 scan scope are open user decisions. Analog qualification and the existing formal deferrals remain open.

The pinned `GPL-0323` warning omits the region name. Its test uses per-iteration regional overflow and whole-chip HPWL relative to the iteration of that region's minimum overflow. The final printed completion belongs to a successful group. [Pinned OpenROAD divergence test](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/gpl/src/nesterovBase.cpp#L3239-L3246)

One lead for a reduced placement reproducer is `p06_reset_75`, the region containing `reset_leaf_copy_166` and its 32 sinks. A read-only comparison of the named regions' ten-iteration samples from iteration 60 through 580 found that only this region met all three warning thresholds at sample 580 when evaluated against its own **sampled** minimum. Its reported overflow rose from 0.1293 at iteration 470 to 0.1676 at 580, while chip HPWL increased by an estimated 22.4% across those samples. OpenROAD evaluates internal values between the printed samples, so this comparison cannot identify the region that actually tripped the safeguard. The next diagnostic is to reproduce the regional behavior on a reduced case and capture the region identity at the divergence check before requesting more chip time.
