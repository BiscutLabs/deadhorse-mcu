# PLAN06 routed chip

## Outcome

The POR pin-access failure is resolved in a GDS-backed LEF. The original LF view passed. Global routing completed with the corrected POR abstract. The first detailed-route database passes OpenROAD connectivity with 2,189 router markers. KLayout streamed the first routed GDS. The user paused the flow during its second antenna repair after two route databases were saved.

## What changed

D128 retires the D119–D127 fence experiments. Their reports remain in the plan, and the retired tools and their parser tests are available at `a10241a`. The Round 2 PDN database precedes fence attachment. OpenDB reported zero regions and zero groups both there and at the second pass input. The control retained the production mapping and strap constraints. It used the wafer.space template's 35% density request, which OpenROAD adjusted to 42% for the available area.

## Experiments

Measured with pinned LibreLane on source `a10241a`. Wall times cover the LibreLane commands from their listed checkpoints.

| Input checkpoint | Change | Result | Wall time |
| --- | --- | --- | ---: |
| Round 2 `pdn/07-openroad-generatepdn/state_out.json` | Bypass fence attachment. Run `Odb.RemovePDNObstructions` through `OpenROAD.GlobalPlacement` with timing and routability enabled for the final pass. | Preliminary placement converged at iteration 508. The final pass entered timing repair at iteration 327 (overflow 0.632) and exited 1 with RSZ-2008 on UART2 RX. | 10,435.16 s |
| D128 `control/04-odb-applydeftemplate/state_out.json` | Repeat only final global placement with `i_chip_core.soc.pins_uartRx_2` protected from resizing for this step. | Exit 1. Timing-driven repair began at iteration 327 (overflow 0.632). At the end of its rebuffer sweep OpenROAD aborted on `inputs[7].pad/Y` with `RSZ-2008`. | 10,248.05 s |
| D128 `control/04-odb-applydeftemplate/state_out.json` | Routability-driven final global placement only. Drop UART resizer protection. | Converged at iteration 1,631 (GPL-1001), exit 0. OpenDB confirmed zero groups, zero regions and UART2 RX unprotected. | 126.43 s |
| D128 final global placement | Run default downstream repair, CTS and routing. | Global routing wrote guides. Initial antenna check stopped with ANT-0008 on unplaced supply aliases. | 16,774.90 s |
| Global-route ODB | Supply existing bonded port shapes to the antenna checker in memory only. | Full checker reported 333 nets and 369 pins. Every output design-view path matched the input. | 8.92 s |
| Global-route ODB with antenna report | Continue stock flow through antenna repair. | Diode insertion completed. Its nested stock antenna checker hit ANT-0008. | 59.40 s |
| Saved diode-insertion ODB | Repeat only the full antenna check using the same analysis view. | One violating net and one pin remained. All design views matched the input. | 7.72 s |
| Saved post-diode antenna state | Resume template flow at post-global-route timing. | Exit 2. Detailed routing stopped during pin access on the POR output. | 53.55 s |
| Post-diode placement | Compare GDS metal and Via4 landings against the labelled Metal4 pin windows. Run the pinned pin-access checker with the POR-only LEF and temporary loads on two unused outputs. | All 16 pins have access. Restoring the original POR LEF reproduces DRT-0073. | 23 s in OpenROAD pin access |
| Post-CTS repair, `route/10-openroad-stamidpnr-2/state_out.json` | Replace the POR abstract in a copy of the ODB and macro configuration. Restart at global routing with the same placement, clocks, wires for power and constraints. | Stopped by user in the second antenna repair. Two routed ODBs saved. | 153,038.82 s |

## Global routing

Measured on the saved production mapping with `OpenROAD.GlobalRouting` in 02:05:06.494. Total usage was 43.42%, with 37,167 units of overflow. Metal2 contributed 6,015, Metal3 contributed 14,052, Metal4 contributed 9,176 and Metal5 contributed 7,924. The global wirelength was 28,001,744 um. Read-only OpenDB inspection counted 167,506 required guided nets and 1,902,175 guide entries. Every required net had guides. Detailed-routing quality requires a separate measurement.

Measured with the same pinned `OpenROAD.GlobalRouting` on the corrected POR abstract in 02:03:51.808. Across 167,506 nets, global wirelength was 27,978,552 um and usage was 43.37%. Overflow fell to 35,926 units (5,780 on Metal2, 13,713 on Metal3, 8,974 on Metal4 and 7,459 on Metal5). In the subsequent detailed router, pin access completed with zero inaccessible macro pins.

The pinned antenna checker tests the placement status of every block terminal before reading guides. `openroad -python -exit scratch/d128_antenna_coverage.py` identified exactly two terminals with placement status NONE. VDD and VSS share their physical rails with the placed DVDD and DVSS terminals. The analysis copied the existing eight power and ten ground Metal5 terminal shapes onto the corresponding aliases in the checker process. The flow retained the original ODB, all routes and all antenna checks. [Pinned antenna checker](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/ant/src/AntennaChecker.cc)

## Comparison baseline

Measured with `AREA_ODB=<checkpoint> openroad -no_splash -exit scratch/d128_area.tcl` using the standard-cell footprint definition in `plan06_round2_stage_metrics.py`. T45 post-CTS contains 167,482 logic cells occupying 5.131282195 mm². Round 2 PDN, preliminary placement and D128 final global placement each contain 135,818 logic cells occupying 3.500994963 mm². Post-GPL repair and detailed placement each contain 163,174 logic cells occupying 4.898266106 mm². LibreLane recorded 02:08:55.226 for repair and 00:00:12.851 for detailed placement in each step’s `runtime.txt`. CTS finished in 00:03:43.726 with 167,035 cells at 5.091781766 mm². Post-CTS setup/hold repair finished in 00:29:08.471 with 169,186 cells at 5.211876768 mm². The area excludes pads, SRAM, analog, fillers, endcaps and taps.

The T45 report records 8 setup, 380 hold, 10 recovery and 50 removal failures at SS, plus 401 hold and 66 removal failures at FF, for its primary RC-clock post-CTS screen. These historical counts use placement-estimated wiring. Extracted D128 timing is pending. [T45 report](T45.md)

## Original detailed-routing stop

Measured with `OpenROAD.DetailedRouting` on source `a10241a`. OpenROAD stopped with `DRT-0073` at `i_chip_core.soc.por/supplyReset_n` and warned with `DRT-0418` at `i_chip_core.soc.por/brownout`. The OpenROAD subprocess ran for 8.103 s. That run produced no detailed-route output state. Its last complete state was `runs/routed-layout/01-openroad-stamidpnr-3/state_out.json`, backed by the diode-insertion ODB.

Inspection of the selected `PorBrownoutMacro.lef` found an interior Metal4 reset pin measuring 1.00 by 0.40 um. The Metal4 obstruction surrounds its access window. The Metal3 obstruction covers the entire macro, and the Metal5 obstruction covers this window from above. These are abstract obstructions. This prompted the GDS comparison below. The brownout pin measures 0.44 by 0.40 um on Metal4. The saved DEF places the macro at (2300, 700) um with orientation N.

## POR pin-access correction

Measured on source `a10241a` with the working-tree routing tools. The T43 GDS contains a continuous Metal4 strip from x = 6.78 to 478.22 um for `supplyReset_n`. Its old LEF exposed 1.00 um of that strip. The corrected LEF retains the original port and exposes nearby drawn metal, including Metal5 already connected by Via4. Global routing must reconsider pin access and capacity within the newly opened edge strips. The chip placement, clock tree, power pins, LF abstract, and both macro GDS files were reused.

Measured with `openroad -exit tools/physical/analog_pin_access.tcl` on the saved post-diode placement. All 14 connected pins had physical access. With `TEST_UNUSED=1`, in-memory receivers exercised the two otherwise open outputs. All 16 pins had access, with 3 Metal4 points on each LF signal and the following POR results. The checker reproduced DRT-0073 at `supplyReset_n` when given the original ODB.

| POR pin | Metal4 access points | Metal5 access points |
| --- | ---: | ---: |
| supplyReset_n | 5 | 2 |
| brownout | 0 | 5 |
| powerOn_n | 1 | 2 |
| threshold[0] | 0 | 3 |
| threshold[1] | 8 | 3 |
| test | 3 | 0 |

`python3 analog/physical/por_route_access.py --views build/t43/analog-abstract09 --output build/plan06/d128/access-release/PorBrownoutMacro.lef` reproduced the LEF supplied to the router byte for byte. `openroad -python -exit tools/physical/update_por_abstract.py` reproduced the input DEF with the original six POR nets or open terminals, placement and supply access. The current run is `runs/por-route`, using `--from OpenROAD.GlobalRouting`.

## Detailed routing on the corrected POR view

On source `a10241a` with the corrected abstract, `OpenROAD.DetailedRouting` completed its first wire-routing pass in 24:48:29 and saved `06-openroad-detailedrouting/drt-run-0/chip_top.odb`. Read-only OpenROAD `design_is_routed -verbose` returned 1 on that exact file. The same `d128_area.tcl` command used for the T45 comparison measured 169,428 logic cells and 5.212939245 mm². This is a pre-antenna-repair checkpoint.

Measured by grouping the complete `drt-run-0/chip_top.drc` records by type and layer:

| Router marker | Metal2 | Metal3 | Metal4 | Metal5 | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Short | 94 | 493 | 1,072 | 404 | 2,063 |
| Metal spacing | 16 | 20 | 41 | 49 | 126 |

The router reported 2,189 markers. The subsequent `check_antennas` found 120 nets and 125 pins with violations. The default first antenna-repair pass inserted 168 diodes and started detailed routing for those changes. Standalone DRC, LVS and extracted timing are pending.

Measured with the stock `KLayout.StreamOut` on the DEF exported from that first ODB. The DEF export and GDS stream-out together took 12.61 s and produced a 195,556,474-byte GDS. KLayout confirmed all LEF cells have matching GDS cells. The local review copy is `build/plan06/d128/first-detailed-route.gds`.

## Saved checkpoints at the user stop

The flow stopped on 2026-12-02 during pass 34 of its second antenna repair. The initial route had 2,189 router markers. The first antenna repair finished with 4,165 markers and reduced the antenna count from 120 to 12 violating nets. These counts come from the two saved `chip_top.drc` files and the `check_antennas` output in `openroad-detailedrouting.log` on source `a10241a`. The elapsed time in the experiment table comes from `por-route-status.txt`.

Both completed ODBs and their DRC reports are saved under `build/plan06/d128/stopped-20261202/build/plan06/d128/runs/por-route/06-openroad-detailedrouting/drt-run-{0,1}/`. The backup also contains the pre-detailed-route LibreLane state, its referenced design views, the corrected POR LEF, configuration and logs. All 20 files matched SHA-256 against the native container originals. The manifest is `build/plan06/d128/stopped-20261202/SHA256SUMS`. The second repair had no saved ODB. Resuming that repair requires using the first repair ODB as input and repeating its unfinished work.

## Open issues

1. Complete the default antenna-repair pass and collect the selected detailed-route checkpoint.
2. The saved global guides still overflow on Metal2 through Metal5. Metal3 has the largest total. The full post-diode global antenna analysis recorded one net and one pin violation. The saved detailed-route passes have router-marker and antenna counts, and the first pass has a connectivity result. Final DRC, antenna, connectivity and LVS checks remain open.
3. Timing and reset-locality decisions require extracted wiring. The signoff GDS, routed netlist, SPEF, class-C and electrical measurements, conditional reset ECO, three-seed package simulation and routed sleep-current estimate remain open.
4. USB timing and placement, the performance floor, T37 scan, analog electrical qualification and other formal debt remain deferred.
