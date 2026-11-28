# PLAN06 Round 0

## Outcome

Round 0 passed the fast design gate on the frozen main working tree based on `e94e205`. T44 is closed under D115. POR release coverage and D117 mode-specific strap checks passed on the saved T45 placement.

## What changed

[Decision D115/D116](../../10-decisions-and-risks.md) and the [ordered brief](../PLAN06-batched-physical.md) record the batch limits and transferred work. Documentation commit `2c0523d` updates the six authorized requirements. The [compliance table](../../../spec/requirement-compliance.md) accounts for all 45 active IDs exactly once and records earlier evidence by scope.

The fast design runner separates current execution from archived evidence and preserves the full-tier path. Missing/stale historical hashes are recorded in a separate report. The active I2C portfolio retains precisely the eight previously identified unproved jobs. Fresh USB wire tests bind the compiled monitors and five test mutations to their run directory. Mapped USB timing classes and related certificate diagnostics stay with the reported deferral.

## Checks run

| Check on the working tree based on `1ef008b` | Result |
| --- | --- |
| `python hw/top/reference/check_soc_map.py` | Passed. Estimated simultaneous demand matches all 40 bidirectional and 14 input-only signal sites. |
| `python tools/check_structure.py --include-untracked` and requirement-ID set comparison | Passed after correcting document encoding. All 45 active requirements have a compliance row. |
| `python -m unittest discover -s tools -p test_ci_tiers.py` | 18 tests passed in a measured 1.243 s. This exercises CI policy, fault handling and report independence. |
| Historical sampled-only audit `python tools/physical/strap_boundary.py --map build/t45/physical-map01 --output build/plan06/strap01` | Exit 2, sampled-only claim contradicted. BOOT_MODE reaches five D pins and a live asynchronous SETN input. CLK_SRC_SEL reaches the production clock mux, POR_BYPASS reaches 32 RN pins and AON_CLK_SEL participates in bootstrap clock selection. The receipt records traced instances and pad identities. |
| Approved topology: `python tools/physical/strap_boundary.py --map build/t45/physical-map01 --output build/plan06/strap-modes01` | Passed. Generated all 16 HF/AON/POR/boot combinations. Each overlay applies its BOOT_MODE case only at the boot sampler D input. Physical checkpoint ECOs require a separate ODB identity binding. The final structural replay in `strap-modes02` also verified each of the four first-stage synchronizer outputs feeds exactly one same-clock second stage. The mode SDC bytes matched the original overlays. |
| POR STA: `python tools/physical/por_release_screen.py` with the eight mode/corner invocations bound by `build/plan06/por03/*/result.json` | Measured 32 recovery and 32 removal checks per configuration in normal POR mode, zero sensitized checks in bypass. This is phase-envelope coverage at estimated placement RC, using assumed macro bounds. The independent review checked the inventories and original timing artifacts. |
| Pin-level differential STA, `python tools/physical/strap_mode_paths.py` as in the [boundary contract](../../../spec/por-release-timing.md) | Passed all 16 strap combinations at SS and FF. Each case preserved all 36 runtime GPIO1 data/event checks at their original reported slack, and conditioned only the eight boot-sample observations. Whole-pad clamps removed all live checks and were detected. All eight underlying screens are in `build/plan06/strap-sta01`. |
| Final POR guard replay on the saved placement, `por_release_screen.py`, primary RC, SS and FF | Both screens reproduced 64 normal checks and zero bypass checks using the final library-hashing and routed-input guards. Measured 81.84 s SS and 84.44 s FF. |
| `python -m unittest discover -s hw/ip/usb -p test_design_evidence.py` | Three tests passed. They exercise receipt-relative checkpoints, simultaneous missing/stale siblings and absence of the acceptance manifest. |

The final `python tools/ci.py --tier fast --output build/ci/plan06-fast03 --usb-evidence build/plan06/usb-evidence/acceptance.json` returned exit 0. The design receipt in `build/plan06/fast03/design.json` reports a measured 1,294.650 s for 32 steps, including both performance-core timing configurations and lockstep. All 19 I²C and 29 USB simulation cases passed. Four named bus assertions and eight I²C jobs remain deferred and unproved. The full tier was outside the brief.

The separate `python tools/ci.py --tier fast --provenance-only --output build/ci/plan06-fast03` reran against the finished worker output with the full local archive visible. Measured wall time was 94.120 s. Its 2,902 reported rows comprise 2,462 current entries, 425 stale entries, 11 missing entries and four invalid groups. Each issue has an identity in `build/plan06/fast03/full-archives-provenance.json`. One stale source is this evolving report. All 32 I²C job/artifact rows and the I²C audit execution are current. The restricted worker had reported 480 issues before the full archive was mounted.

The historical USB audit strictly flags the changed `tools/formal.py` and keeps the packet, sampling and physical archive warnings visible. A separate packet replay checked the exact historical tool bytes against every receipt, established that the only parsed-code change was the bus-cover engine literal in `main`, and ran the original auditor with the historical tool and freshly matched CDC models. All twelve claims authenticated without rerunning a solver. `build/plan06/packet-bus-tool01/{identity.json,replay.json,audit/result.json}` records the tool hashes, exact command and claims. Independent review reproduced the parsed-module equality and checked all six distinct archive receipt hashes. The original audit took 8.228 s. This covers the packet models only. The full USB archive remains stale.

## Numbers

Prior measured production evidence is retained at the [T44 handoff](T44.md#amended-closeout). D115 accepts the compact area of 5.131315 mm². Non-USB BIST removal of −0.247452 ns SS and −0.409278 ns FF transfers to Round 2. The held USB list includes −0.804544 ns SS reset recovery, mapped engine FP data at 13.162890 ns against 12.5 ns, and the three previously failed routed data classes below. The last three were read from the archived route via the provenance collector. No new routing was done.

| Deferred USB routed class | Measured path | Previous delay / limit (ns) |
| --- | --- | --- |
| FP | `_7539_/Q → _7663_/D` | 17.008488 / 12.5 |
| FC | `_7640_/Q → _7151_/D` | 15.968458 / 15 |
| FF | `_6343_/Q → _7318_/D` | 15.318545 / 15 |

The first fast design run, `python tools/ci.py --tier fast --output build/ci/plan06-fast01 --usb-evidence build/plan06/usb-evidence/acceptance.json`, stopped at the T14 bus cover. Its active design receipt records 423.72 s; the timeout and partial reachability witnesses are in `build/plan06/fast01`. The unchanged 144-frame, 120 s cover job has a long prefix before the 128-cycle bus timeout. The revised portfolio retains both original engines and adds an independent BTORMC search unrolled from reset with its first query at frame 131. The focused run, `sby -d build/plan06/bus-cover-portfolio01 build/plan06/fast01/portfolio.sby`, reached all ten cover statements in a measured 11 s according to SBY. Independent `btorsim -c` replay on the original timed-out BTOR model validated all ten distinct fresh witnesses in 0.438 s including controls. Truncation and a malformed witness were both rejected. This is finite cover reachability, with all fairness and return-data deferrals unchanged.
The eight differential strap STA jobs ran from 19:44:58.091 to 19:57:52.726 UTC (measured 774.635 s elapsed), overlapping fast CI. They compared 1,152 live path observations. The T45 map sampler is `_233120_/D`; the independently rebound sampler on the physical ECO parent is `_233783_/D`.

The eight POR screens overlapped between 19:28:42.097 and 19:34:06.765 UTC, measured 324.668 s elapsed. Per-job start/end times are in the receipts. Worst loads were 0.05921764 pF SS and 0.05870565 pF FF against the assumed 0.100 pF envelope. These measurements preceded the final driver edits to reject routed inputs and check library file hashes before and after STA.

In the earlier focused audit, all 32 I²C job/artifact bindings were current. The preliminary USB archive traversal checked 7,452 bindings, reporting 405 stale and 11 missing entries plus three invalid aggregate groups. The twelve-claim packet model was rebound to the current CDC using emitted model identity. The joint packet, sampling and physical archive still fails its complete binding checks. The isolated fresh sampling simulation recorded six passing cases including all five injected faults. Detailed IDs appear in `build/plan06/{i2c-audit02,usb-audit02,packet-cdc02}/result.json`.

## Deviations from the brief

D117 authorizes the mapped strap topology and preserves the live pad. D118 authorizes the ordinary block mappings required by fast CI. Neither consumes a full-chip run.

## Open issues

The second frozen fast run passed the bus cover, bus timing, UART and SPI before the I2C simulator encountered a read-only work directory. The partial design receipt recorded 712.089 s. The third run uses a fresh writable simulation directory per suite and read-only archived receipts. Its immutable inputs are in `build/plan06/fast03/input`. The third run passed. Its ordinary block mappings consumed zero chip-flow runs. Preserve the T44 non-USB audit leftovers for the appropriate round. USB timing/placement/recovery, S1/Q16, T37 scope, analog electrical qualification and the remaining formal debt stay deferred.
