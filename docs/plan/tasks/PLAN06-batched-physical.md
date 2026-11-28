# PLAN06 Batched chip qualification

Work on main using the production chip after T45. Decisions D115 and D116 were approved on 2026-11-28. Keep functional, electrical and timing limits and retain failed receipts.

## Order and run budget

| Round | Work and exit |
| --- | --- |
| 0 | Separate fast design regression from evidence provenance. Run fresh design checks. Audit all stale bindings, including I2C model/jobs and USB CDC evidence. Close T44 with the amended area decision. Sync the six named requirements and publish the evidence for every requirement. Bind and test the POR release boundary and the actual strap paths before changing constraints. |
| 1 | Check where every asynchronous GPIO event-capture output goes, including firmware disable. Add a structural check if only the two-stage synchronizer observes it. Otherwise resolve pulse truncation. Batch only other identified non-USB RTL issues. Freeze the changes and pass fast design CI before a single production emission and mapping. Reuse the current mapping if RTL is unchanged. Prepare Round 2 configuration and Round 3 tests concurrently. |
| 2 | Run production floorplan, placement with regional non-USB reset leaves, CTS, post-CTS setup/hold repair, routing, extraction, corner STA, DRC/LVS/antenna and GDS. Export the routed netlist and SDF. Collect area per stage, clock/corner slacks, electrical endpoints, congestion, overflow and physical violations by category. Record USB separately. While running, attempt T33 shutdown/startup ownership and T23 DMA range within one triage round each, and prepare the sleep-current method. |
| 3 | Reuse the routed netlist and SS/FF SDF. Run package-pad cold boot and both-image load, a flight-loop excerpt, deep sleep with GPIO/timer wake, each warm-reset source and backup-strap boot. Use three initialization seeds. Record USB descriptor as a deferred observation. Estimate retained current at TT/25 °C including SRAM and analog, against 50 µA. Group all failures by cause and proposed fix. |
| 4 | If there are fixable non-USB findings, freeze them together, restart from the earliest affected step, repeat the physical collection and affected routed tests. Stop and report. |

Allow at most two full chip runs. Constraint, placement-region and flow-only changes reuse mapped RTL or an intact LibreLane checkpoint. A valid run continues to its exit or stated stop. Findings go into the following batch. Log start and end times for long runs and parallel work. Each round reports changes, measured before/after results, carryover, deferrals and elapsed time.

## Reserved and stop conditions

Report USB data/reset timing and placement as deferred. S1/Q16 and T37 scope await user decisions. The fixed and hard-float worst-loop times at nominal 8 MHz are estimated as 4,350 / 8 = 543.75 µs and 9,007 / 8 = 1,125.875 µs from the integrated cycle measurements. Defer analog electrical qualification beyond timing models and all formal work outside the two named attempts.

Stop and ask before USB or performance RTL, a third chip flow, or a requirement change beyond the six text updates. On routing failure, overflow, large DRC/LVS counts or inability to complete routing/DRC/LVS, preserve and group findings before reporting. No scan or performance implementation is authorized.
