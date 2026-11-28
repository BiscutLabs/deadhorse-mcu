# T45 Alternate 48 MHz clock input

## Goal and scope

User request, 2026-11-28. Provide a board-selectable clock backup for bring-up
when the primary source is noisy or dead. Plan the use of two distinct pads,
one for an independent external clock and one for hardware source selection.
Implementation is unassigned. Pin allocation and board operating conditions
below are proposals for review.

The D78 production primary is the board oscillator on dedicated `OSC_IN`.
A board PLL could drive this input. The chip itself contains no high-frequency
PLL. The backup must reach both USB and the main divider without depending on
edges from the primary. The separate AON RC and its existing clock fallback
remain available through either high-frequency selection.

## Read first

AGENTS.md, plans 03/06/07/08/14, STATUS, D78/D81/D109/D113, the T33,
T37, T38, T43 and T44 reports, and the SoC and power/reset specifications.
Trace `hw/top/reference/soc.yaml`, the physical slot and pad map,
`DeadhorseSoc`, `ResetBootstrap`, oscillator control and chip clock SDC.
Use the task-execution, clocked-design, reference-model, formal and GF180
timing skills for implementation.

## Proposed interface and operating contract

| Pin | Board connection | Behaviour |
| --- | --- | --- |
| Existing `OSC_IN` | Primary 48 MHz source | Selected by default |
| New `EXT_CLK_IN` | Independent 3.3 V CMOS clock | Selected in backup mode. Must meet the same frequency, duty-cycle, jitter and pad limits as the primary when USB is used |
| New `CLK_SRC_SEL` | Static strap with board pull-down | Low selects primary, high selects backup. Set before power-up and hold fixed while powered |

One clock mux feeds the existing USB root, stability counter and registered
divide-by-six main root. The existing design rates are 48 MHz for USB and
8 MHz for main. Selection needs neither firmware nor a working primary.
Changing source in the field uses a power-down, strap change and restart.
Live switching and automatic clock-fault detection would need their own
operating contract. The stability counter counts edges; it cannot certify
oscillator jitter. Board acceptance must cover clock quality.

## Ordered work

1. **Resolve the two pads before RTL.** Logical inventory measured on
   `da9044c` with `python phys/gf180-ws-1x1/check_pad_map.py --template
   build/t43/template02 --output build/t45/plan-pad-inventory01` assigns
   all 12 ordinary input pads, all 40 bidirectional pads, and dedicated
   clock/reset. Only the two north analog sites are unassigned. First check
   whether the pinned slot permits qualified 3.3 V digital receivers there,
   including voltage levels, ESD, power-off behaviour, clock bandwidth and
   timing views. If feasible, present the two indices, receiver cells and
   board connections. If infeasible, present two named digital pads and the
   precise functions or simultaneous uses that would be lost. Obtain pinout
   approval before modifying the production map or surrendering any function.
   For each approved pin, publish the board signal, slot side/index,
   `chip_top` PAD port, pad instance and receiver pin, `chip_core` net,
   Chisel port and mux input/select in one table. Carry the assignment through
   `soc.yaml`, `phys/gf180-ws-1x1/pad-map.yaml`, chip assembly and SDC.
   Audit connectivity on the mapped chip and placed pad ring against that
   table, including receiver enable and any output-driver disable.
2. **Bind the selected root.** Implement the mux at the production clock
   boundary, with a characterized mux timing path in each mode. Trace every
   use of raw `OSC_IN`, including reset/qualification and test clock entry.
   Specify T37 scan-clock selection and keep JTAG TCK independent. Preserve
   the divider phase/reset contract, CDCs, startup delay, timeout/fault
   indication, USB hold and retained wake sequencing. With the selected
   clock absent at start, AON continues and main stays held. Account for
   `OSC_EN` in both modes. In backup mode require the board to supply clock
   edges during startup and operation and obey the existing stop/start
   policy, or explicitly qualify a bench-only continuously driven mode and
   its standby-current impact before adoption.
3. **Verify from the pads.** Boot on each source with the other stuck low,
   stuck high, and toggling independently. Exercise both AON strap settings,
   POR/warm reset, sleep/wake and USB traffic. With the selected input
   missing, drive only the unselected input and check that it cannot advance
   qualification or release main. Check USB edges, divider ratio/duty and
   absence of extra pulses against an independent clock monitor. Include
   swapped mux inputs and a stability counter wired to the raw primary as
   negative controls. Record the static-strap assumption for formal checks.
   Reuse the package-pad suite delivered by [T46](T46-chip-pad-end-to-end.md).
   T45 owns its two-source replay and clock-specific fault cases. Drive clock,
   select and reset at their outward-facing PAD ports through the approved
   receiver models. Use an independently scheduled testbench timebase so
   holding the primary static cannot stop the testbench. Read-only internal
   probes may diagnose clock edges. End-to-end success must also be visible
   outside the chip. Observe a boot UART reply, have a USB host request and
   validate the device descriptor over D+/D−, and exercise a firmware GPIO
   input-to-output echo with the
   tester driving the input pad and sampling the output pad. Run these
   cases with each clock selection. Check released GPIO drive before the
   tester takes ownership. Inject an incorrect pad-index binding and require
   the chip-top test to detect it. Identify the unit, SoC-port or chip-pad
   boundary of every reported test.
4. **Time both modes.** Define both input clocks, case-analyze the strap
   separately and propagate the selected clock and its generated /6 clock.
   Cover both AON selections, the existing USB timing classes and clock/test
   modes. Check minimum high/low pulse width, clock slew, gating checks and
   reset recovery/removal at existing SS/FF corners. Report pad-to-root
   timing, area and changes against the same-revision primary baseline.
   Identify inherited T44 and USB failures explicitly. Any change that
   conceals a live clock path or introduces a new failure needs resolution.

## Acceptance (unverified)

- [ ] Approved two-pad map and board strap/drive contract. SoC map, slot
  inventory, mapped receiver-to-mux trace and placed pad binding checks
  pass with every existing function accounted for.
- [ ] Simulated chip pads deliver the expected ROM UART reply, USB device
  descriptor and firmware GPIO echo under each clock selection. Pad-driven
  startup, fault, divider and retained-wake cases pass. Each injected
  fault is detected. Formal results list assumptions, covers and remaining
  bounds.
- [ ] Mapped and post-CTS reports identify the active parent at every
  affected root, compare both source modes and retain existing limits.
- [ ] Update the production clock/pin specs and T37/T38 handoff. Record
  commands, revisions, measured results, board assumptions, open failures,
  CI status and independent review in `docs/plan/tasks/reports/T45.md`.

## May change

After pinout approval, the pad and clock bindings, clock constraints,
board/SoC specifications and affected verification. Revisit scope with
the user if a primary on-chip PLL, live source switching, an additional
power-control pad or a change to reset behaviour is required.
