# PLAN06 Round 2

## Outcome

Stopped at the first global placement step. Floorplan, pad ring, macro placement and power-grid generation completed. OpenROAD returned GPL-0305 before CTS or routing. One of two authorized chip traversals was consumed. Round 3 has no routed netlist or SDF.

## What changed

The first traversal used the existing production mapping, the original USB placement group and 367 non-USB groups binding each reset leaf to every assigned sink. Round 0 strap modes and the POR model were included. The [flow driver](../../../../tools/physical/plan06_round2_flow.py) preserves each state, raw diagnostics, stage timing and start/end stamps. Round 2 introduced no production RTL change.

In parallel, the DMA and oscillator proof attempts produced the results below. The [retained-current method](../../06-power-clock-reset.md) inventories placed cells and supplies and requires routing/extraction evidence for a routed estimate.

## Checks run

| Check and artifact | Result |
| --- | --- |
| `python3 tools/physical/plan06_round2_flow.py --inputs build/plan06/round2-input03 --output build/plan06/round2-run01 --gate build/plan06/round1-gate01.json --physical-review build/plan06/round1-combined-review.json --execute` in the pinned native environment, reviewed source published at `165bb77` | Mapped Verilog readback matched. Floorplan and PDN completed. The first global placement process exited 2. Commands and checkpoints are in `build/plan06/round2-run01/commands.json`. |
| OpenROAD placement diagnosis, `build/plan06/round2-gpl-failure.log` | Only groups 365 and 366 still printed after iteration 500. Overflow stayed at 0.1086 and 0.1122 through iteration 680. The terminal error was an infinite or NaN gradient step. OpenROAD did not attribute the invalid operation to a particular group. |
| Read-only SS/FF stage measurement, `plan06_round2_stage_metrics.run` on the saved floorplan, pad ring and PDN ODBs | The first reporting script used Python method spelling in Tcl. A read-only replay with corrected method names measured area on all three checkpoints and electrical counts on pad ring and PDN. OpenSTA signaled 11 building the graph on the pre-pad floorplan. Logs and corner reports are in `build/plan06/round2-readonly01/stage-measurements`. |
| DMA finite-transfer performance SRAM range, [proof ledger](../../../ledger/dma-formal.md) | Full-width one-step induction on the original four-channel finite-transfer assertion passed. Both base and transition were UNSAT. The revised conjunction also proves the stored circular bits stay clear under the existing finite-transfer stimulus. Permitting a write four bytes beyond the end tripped the original assertion at bound 4. Independent `btorsim -c` replay of the mutated model and witness returned 0. Circular-DMA proof debt is separate. |
| T33 oscillator source ownership, [proof ledger](../../../ledger/osc-formal.md) | Unbounded proofs passed for full-width local startup count and local close-command/reply ownership, hold refusal and gate closure. Six covers were reached. Both deliberately faulty implementations failed the relevant behavior property. FIFO lineage through the AON crossing and complete system shutdown/retained-hold composition remain open. |
| R-PWR-3 current method, [estimate and exclusions](../../06-power-clock-reset.md) | On the saved **T45 post-CTS placement**, estimated known current is 6.716 / 7.308 / 8.303 µA at TT, 25 °C and 3.3 V. At the equal-state estimate, 42.692 µA of the 50 µA budget remains for omitted terms. Complete POR at 3.3 V, AON switching and pad loading are among those terms. No routed current estimate or requirement pass. |

## Numbers

Measured on `round2-input03`. UTC intervals below use the logged timestamps. Durations use each command's monotonic clock.

| Physical step | Result | Measured seconds |
| --- | --- | ---: |
| Readback | Passed | 12.3 |
| Floorplan stage | Passed | 12.7 |
| Power-net normalization | Passed | 5.6 |
| Pad ring, macro placement and PDN | Completed. PDN reported zero VDD/VSS connectivity violations. Warnings include 67 PDN-0110 and 27 PDN-0195 entries. | 143.6 |
| Attach reset groups | Passed | 11.5 |
| Placement through `GlobalPlacementSkipIO` | Failed, GPL-0305 | 164.7 |

The traversal ran 20:31:41–20:37:47 UTC. The saved checkpoints contain **3.500995 mm²** across **135,818 logic cells** by the ODB footprint definition. T44's accepted **5.131315 mm²** is post-CTS; this run produced no comparable post-CTS area. The pad-ring and PDN preplacement electrical reports used no extracted layout wiring. SS reported 6 capacitance, 30,911 slew and 43 fanout violations. FF reported 6, 20,507 and 43 respectively. No projected or routed timing closure follows from these values.

| Required routed output | Round 2 result |
| --- | --- |
| Setup, hold, recovery and removal by clock/corner, including the transferred BIST and USB paths | Unavailable. No CTS or routed checkpoint. The two non-USB BIST removal misses and archived USB values stand as reported in [Round 0](PLAN06-round0.md). |
| Routing congestion/overflow, electrical, DRC, LVS, antenna and GDS | Unavailable. The observed overflow is the placer's density metric. There is no router overflow measurement or signoff violation count. |
| Extracted netlist, SPEF, SS/FF SDF and Round 3 seeded package simulations | Unavailable. Functional boot evidence is available: `python3 phys/gf180-ws-1x1/dv/pad_challenge.py --output build/plan06/pad-challenge-maintained01 --workers 5` ran five cases in a measured 55.085 s using the archived T46 production model. Primary and backup passed; both swapped lite images and a one-bit mutation produced a wrong package-pin response and were rejected. |

The first DMA induction query and fault test ran 20:35:31–20:35:42 UTC during the flow. The first changed T33 proof attempt ran 20:36:37–20:37:21 UTC during placement. The final DMA attempt ran 20:38:04–20:38:59 UTC, measured 52.993 s including a 50.843 s induction step. The final T33 run ran 20:38:10–20:38:33 UTC, measured 22.502 s. Those final proof results followed the placement stop.

## Deviations from the brief

The placer failed before producing a reusable placed ODB. The post-PDN ODB and the failing step's inputs were preserved. No second traversal, synthesis, routing or signoff was started.

## Open issues

- **Round 4 proposal awaiting approval.** Groups 365 and 366 contain respectively one leaf plus three sinks and one leaf plus two sinks. Both used 2×2 bins. Two other groups using 2×2 bins converged. The two stalled fences are 854 µm apart. First preflight local legal row sites for the seven cells inside their existing fences and retain the geometric leaf-to-sink limits (69.44 and 59.92 µm). Removing these two undersized regions from the density optimization while retaining their legal local coordinates is a candidate fix. Preflight must also preserve USB placement, capacity and the other group bindings. Restart at the post-PDN checkpoint only after the batch decision. No measured improvement is claimed.
- Round 3 timed simulation still needs a qualified simulator. Pinned Icarus ignored an injected increase on a GF180 mux-select SDF arc and did not exercise the sequential timing-check control. Functional package simulations and cell-delay-only checks cannot qualify routed behavior. The simulator choice remains separate from the placement decision.
- USB timing, USB reset recovery and placement stay deferred. S1/Q16 performance and T37 scan scope remain open user decisions. Analog electrical qualification and outstanding formal work outside this round retain their previous status.
