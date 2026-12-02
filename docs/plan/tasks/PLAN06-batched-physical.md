# PLAN06 Batched chip qualification

Work on main using the production chip after T45. Decisions D115 and D116 were approved on 2026-11-28. Keep functional, electrical and timing limits and retain failed receipts.

## Order and run budget

| Round | Work and exit |
| --- | --- |
| 0 | Separate fast design regression from evidence provenance. Run fresh design checks. Audit all stale bindings, including I2C model/jobs and USB CDC evidence. Close T44 with the amended area decision. Sync the six named requirements and publish the evidence for every requirement. Bind and test the POR release boundary and the actual strap paths before changing constraints. |
| 1 | Check where every asynchronous GPIO event-capture output goes, including firmware disable. Add a structural check if only the two-stage synchronizer observes it. Otherwise resolve pulse truncation. Batch only other identified non-USB RTL issues. Freeze the changes and pass fast design CI before a single production emission and mapping. Reuse the current mapping if RTL is unchanged. Prepare Round 2 configuration and Round 3 tests concurrently. |
| 2 | Reuse production PDN and run unfenced global and detailed placement, CTS, post-CTS setup/hold repair, routing, extraction, corner STA, DRC/LVS/antenna and GDS. Export the routed netlist and SPEF. Collect area per stage, clock/corner slacks, electrical endpoints, congestion, overflow and physical violations by category. Record USB separately. While running, attempt T33 shutdown/startup ownership and T23 DMA range within one triage round each, and prepare the sleep-current method. |
| 3 | Use the routed netlist with functional cell models. Extracted multi-corner STA supplies timing. Run package-pad cold boot and both-image load, a flight-loop excerpt, deep sleep with GPIO/timer wake, each warm-reset source and backup-strap boot. Use three initialization seeds. Record USB descriptor as a deferred observation. Estimate retained current at TT/25 °C including SRAM and analog, against 50 µA. Group all failures by cause and proposed fix. |
| 4 | If there are fixable non-USB findings, freeze them together, restart from the earliest affected step, repeat the physical collection and affected routed tests. Stop and report. |

D128 limits new whole-chip mappings to the D116 budget. Reuse the Round 2 PDN checkpoint for the fence-free control, with default template density and timing- and routability-driven placement. Continue through routing, extraction, STA, DRC, LVS, antenna and GDS. Preserve the first routed result even with timing or DRC findings. Compare it with T45 post-CTS, distinguishing extracted and estimated RC.

If routed measurements identify non-USB class-C or reset electrical failures, reassign affected reset sinks between leaves of identical cohort, clock domain and pipeline depth. Use placed coordinates, move affected leaves to their clusters and legalize before restarting at CTS. Keep the same cells and fanout limit. Verify every reset path and inject a wrong-depth fault. Compare the routed results before and after.

Restart exploratory runs at the latest valid checkpoint. Record input, change, result and wall time in one row. Reserve independent review and bindings for the final accepted run. Stop after three consecutive runs on one failure without progress. Retain D119–D127 reports as history. D128 supersedes their fence and SDF/CVC work.

## Reserved and stop conditions

Report USB data/reset timing and placement as deferred. S1/Q16 and T37 scope await user decisions. The fixed and hard-float worst-loop times at nominal 8 MHz are estimated as 4,350 / 8 = 543.75 µs and 9,007 / 8 = 1,125.875 µs from the integrated cycle measurements. Defer analog electrical qualification beyond timing models and all formal work outside the two named attempts.

Stop for unfenced control divergence, failure to complete routing, unexpected LVS discrepancies, or a fix requiring RTL. Group violations by root cause. USB placement and timing, performance floor, T37 scope, analog electrical qualification and other formal debt remain deferred.
