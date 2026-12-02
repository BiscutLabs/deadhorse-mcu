# PLAN06 placement divergence diagnosis

## Outcome

The replay identified `p06_reset_75` at iteration 583 as the sole region that triggered OpenROAD's divergence guard. PLAN06 remains blocked at global placement.

## What changed

The [replay driver](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_placement_replay.py) loads the archived LibreLane `OpenROAD.GlobalPlacement` step and its six input views. It verifies the source checkpoint, timing constraints, invocation and tool identity. A [GDB observer](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_gpl_trace.py) reads the region, regional overflow and whole-chip half-perimeter wirelength (HPWL) at the point where the native solver takes the divergence branch. The [decoder](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_gpl_decode.py) independently reconstructs attribution from per-iteration native debug output. Neither observer changes the solver's decision.

## Checks run

Pinned OpenROAD `dcf36133a369abc8f3c5e5738cd4d82e4903c0e0`, LibreLane 3.1.0.dev3, production checkpoint ODB SHA-256 `5d9b49dafe2d40b66f9adf9561983b332c74da5a9bb74a93066e016b43d8434c`, project base `01c0a61`. Native commands use the staged project directory:

```sh
python3 tools/physical/plan06_placement_replay.py preflight --observe-branch --output build/plan06/replay-preflight03
python3 tools/physical/plan06_placement_replay.py execute --observe-branch --output build/plan06/d120-replay01
python3 tools/physical/plan06_placement_replay.py analyze --output build/plan06/d120-replay01
python3 -m unittest discover -s tools/physical -p test_plan06_gpl_decode.py
```

Preflight reached the solver command with the original libraries, ODB, SDC and arguments, then stopped before solver entry. The decoder tests exercise an unambiguous trigger, uncertainty at the rounding boundary, resets of the stored minimum, wrong group or HPWL, and incomplete or inconsistent observations.

GDB 17.1 interprets the solver's fields using debug types built from the [pinned compiler, libraries and source headers](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_gpl_trace_types.lock.json). Rebuilding the debugger type information with `python3 tools/physical/plan06_gpl_trace_types.py --source <pinned-OpenROAD-checkout>` reproduced the qualified object hash. The running solver is the original executable. A mismatched type object was rejected before launch.

On the unchanged reduced fixture, debugger measurements matched all three named region completions and yielded zero divergence events. In a separate copy of that fixture, a test-only debugger set four prescribed values to exercise the actual warning branch. The observer recorded the correct group, iteration and all four values, and propagated the solver's failing exit code. Only the read-only observer was used on the production replay. See `build/plan06/branch-observer01/result.json`.

The checkpoint preflight passed. OpenROAD reproduced one `GPL-0323` warning and stopped with `GPL-0307` (native exit 1). The diagnostic's independent analysis passed. All 20,973 periodic rows, named convergence messages and warning/error rows compared equal to the archived D119 run. The decoder found exactly one candidate across 367 regions. Independent review verified the observer identity, the checkpoint and group hashes, the decision operands, the original ODB membership and the sampled iteration of minimum overflow. The four decoder tests passed. Receipts are in `build/plan06/d120-replay01/{result,attribution}.json`, `build/plan06/decoder-independent01/incident.json` and `build/plan06/branch-observer01/direct-final.json`.

## Numbers

Measured with the commands above on the D119 checkpoint at project base `01c0a61`. Target density was 0.35, the maximum density-penalty coefficient was 1.02 and OpenROAD used 32 threads.

| Measurement | At region 75's minimum (iteration 487) | At the warning (iteration 583) |
| --- | ---: | ---: |
| Regional overflow | 11.49523% | 16.54865% |
| Whole-chip HPWL, µm | 14,548,468.0195 | 17,479,036.677 |

The guard requires current overflow below 20%, a rise of at least 2 percentage points, and a whole-chip HPWL increase greater than 20% against the reference saved at that region's minimum. The calculated increases were **5.05342 percentage points** and **20.14349%**. The guard stores its reference in single precision (14,548,467.712 µm). The table uses integer database units from the native trace, converted at 2,000 DBU/µm.

The saved ODB binds region 75 to `i_chip_core.soc.reset_leaf_copy_166` and 32 reset sinks. Of these, 18 use the main clock and 14 use the gated performance-core clock. The read-only debugger and the independent iteration-log decoder identify the same group. The [reduced fixtures](PLAN06-region75.md) converged for this group, and the HPWL operand covers the whole chip. The observation therefore identifies the failing guard without establishing a defect in the fence or its reset logic.

The placement step ran from 22:01:50 to 22:16:08 UTC on 2026-11-28, 14 min 17 s by the UTC timestamps. The step's monotonic timer measured 827.16 s. Preflight took 2.04 s on its monotonic timer. The raw placement log SHA-256 is `06db3e0b74c1ddfc961651fb5c13a351da47c0b9275d9a60677449208a1f9784`. The debugger event log SHA-256 is `9ec350a6d30cbf59dfac87699b3e141bffe044fe620660fa1a127e2727fb0713`.

## Deviations from the brief

D120 authorized a placement-only replay in addition to the three previously consumed chip traversals. The run excludes all later physical stages.

## Open issues

CTS, routing, extracted timing, signoff and routed pad simulations remain open. The USB timing deferrals and the open performance and scan decisions remain under D115/D116.
