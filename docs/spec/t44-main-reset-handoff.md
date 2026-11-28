# T44 main-clock reset handoff proposal

The user approved the implementation and measurement trial on 2026-11-27. The candidate releases the existing gated-main distribution stages from a flop clocked on the **falling edge of ungated divided main**. It uses one logical handoff for cold and one for warm. This places the release transition between the rising edges that clock the consumers.

### Which paths it addresses

The frozen candidate is c4d8c39 plus the working sources identified in the [T44 report](../plan/tasks/reports/T44.md). Measured counts below are for observed negative removal endpoints in the existing manifest C group. They come from grouping the negative C rows of `build/t44/reset-balance-{ss,ff}01/rc/checks.tsv` by launch pin. The flow commands and evidence for both AON modes are in the report.

| Ungated main launch | SS endpoints | FF endpoints | Intended gated destination |
| --- | ---: | ---: | --- |
| coldMain, `_234404_/Q` | 40 | 40 | cold distribution for debug main and BIST |
| warmMain, `_234474_/Q` | 46 | 126 | warm distribution for ordinary main consumers |

Independent review joined the failing sinks to their original distribution stages and replicas. The redirection applies to all 40 cold-stage and 225 warm-stage RN pins in this mapping, including warm endpoints that currently pass. Rebind by logical role after the new mapping.

The worst measured SS removal is −2.131896 ns. Clock arrival at the gated leaf is 22.222799 ns compared with 16.225424 ns at the ungated cold root. The current RTL connects the rising-edge root Q directly to the leaf RN. A high fanout buffer tree can deliver deassertion inside the removal window even though both flops use divided main. The measured FF worst is −0.908084 ns.

### RTL boundary

In `SocResetDomains`, retain the existing rising-edge coldMain and qualified warmMain roots. Add two internal release signals to `SocResetReleases`. For each, implement a falling-edge, asynchronously cleared Chisel register with D tied high and active-low clear driven by its respective existing root Q. Use the same ungated divided clock that feeds the roots. A falling clock edge following parent release sets the handoff. Parent assertion clears it even with either clock stopped.

Use these new signals only as the common asynchronous reset inputs of the main-clock `ResetDistribution` instances in `DeadhorseSoc` and `SocI1Peripherals`, including both logical warm instances that mapping may merge. Keep their existing positive-edge data pipelines and leaf depth. The bootstrap, oscillator executor, pin epoch and reset-history logic keep their existing root connections. In particular the signal that enables the main clock must remain available while the gate is closed. No extra cohort or raw reset input is needed.

With a running divider, a parent releases on rising edge R0. The handoff releases on F0. The first and second distribution stages can advance on gated rising edges R1 and R2. The existing pipeline first sees the parent on R1 as well. A closed gate admits no rising edge. If the oscillator stops before F0, the handoff waits for an actual falling edge. If the parent asserts again first, asynchronous clear takes priority. Validate these statements at the physical ICG and at module boundaries, including the first edge after wake. A cold start must establish asserted state through the parent without relying on an initial clock edge.

### Timing contract and qualification

R0/F0/R1/R2 describe ideal logical edges. Check the first physically propagated gated edge against the root and handoff transitions. Include withdrawal and reassertion of the warm release permit while raw warm reset stays inactive. The warm handoff must clear on the resulting parent-low interval, and can rise again only on a qualifying falling edge. Exercise initial assertion with the divider parked in either phase using both the default simulator and four-state startup checks.

As a feasibility check, `python tools/env/run.py run -- python scratch/t44_handoff_model.py` enumerated 17 reachable states in a small reference model initialized with asserted reset. It permits the parent to assert at any time and release only on a rising edge, permits the gate latch to change while the divider is low, and permits stopped clocks. All reachable states agreed on both consumer pipeline bits. A mutant that waits an extra falling edge diverged on rise, fall, rise with the gate open. This checks the intended digital sequence. The RTL, ICG mapping, cold initialization and physical pulse behavior require the implementation checks below.

Time both legs as class C. Check root Q to falling-edge handoff RN and handoff Q to every rising-edge distribution RN. Also check the existing leaf-to-consumer arcs. For the nominal 8 MHz, 50% duty divider the estimated edge spacing is 125 ns / 2 = 62.5 ns. This is edge spacing only. Propagated rise/fall insertion delay, duty cycle, reset propagation, uncertainty and library checks determine slack. Preserve asynchronous assertion and verify its propagation and minimum pulse width with the extra cell in the path.

Trace the actual falling edge in the mapped GF180 cell or its clock inversion through to the original divided clock. Extend the structural binder and clock audit for this specific edge relationship. Require a mapped witness for each handoff and mapped replica, bounded leaf fanout, real recovery/removal checks on both legs and SS/FF reports in both AON modes. Preserve the existing clock definitions and USB exception envelope. A collector that drops falling-edge sinks or selects only same-edge paths must fail its fault control. The earlier CTS replay produced an identical database, so this RTL candidate needs fresh mapping, placement, repair and CTS.

### Acceptance of an implementation trial

1. Compare old and new asserted state and release on each accepted gated-main rising edge. Exercise open/closed gate, stop high and low, short qualifying reset pulses, warm reassertion around F0, cold-only debug retention on warm reset, and boot with the oscillator initially stopped. Verify async assertion without any clock and no premature release. Faults should bypass the falling-edge flop, disconnect its async clear, and delay one leaf by a cycle. The direct bypass can be functionally equivalent at sample edges, so detect it structurally and through timing coverage.
2. Bind all formerly failing endpoints to their logical destination roles after remapping. Check protected core/FPU correspondence, mapped replication equality and physical reset-pin/electrical coverage. Recheck first gated-edge ordering across ROM, debug, BIST and ordinary main consumers. Stop if required behavior or release order changes.
3. Run the existing T44 verification and physical checks. Acceptance still requires zero class-C recovery/removal violations at SS and FF, zero reset-net electrical violations, logic area below 5.113576 mm² and final fast CI. The earlier unclassified source contributions and retained GPIO event checks still require their own accounting. If class C fails after this trial, retain the path and stop.

The [task report](../plan/tasks/reports/T44.md) records verification and physical measurements for the approved trial.
