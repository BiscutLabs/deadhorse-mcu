# Task briefs

Read [../../../AGENTS.md](../../../AGENTS.md) and the assigned brief's Read first
list before work. Progress lives only in [../STATUS.md](../STATUS.md).
PLAN03 prepares T32-T38; D88/D89 add a finite T39 core/SoC regression ahead
of physical acceptance, with broader qualification explicitly deferred.
T40 is scheduled after PLAN05 design changes and Phase 2 qualification. Its
D102 scoped-test policy is a current task-specific exception, not a waiver of
PLAN05 phase-end checks. D92-D101 and D102 are recorded together in plan10.
Writing a brief does not start implementation. D76
requires fast CI on main before new block work and after every task, and full
CI at each I2/I3/I4/I5 exit. Historical no-CI instructions below describe earlier
checkpoints; current progress and evidence live only in STATUS.

| ID | Brief | Dependencies | Readiness |
| --- | --- | --- | --- |
| PLAN01 | [Decision reconciliation](PLAN01-reconcile.md) | User approval conversation | Assigned documentation work |
| PLAN02 | [General-purpose MCU scope](PLAN02-general-mcu.md) | User decision D69 | Documentation only; no CI or RTL changes |
| PLAN03 | [SoC consolidation and tape-out planning](PLAN03-soc-consolidation.md) | User decisions D72–D76 | Assigned on main; ordered B1–B6; no new peripheral RTL |
| PLAN04 | [Tapeout clock/reset architecture](PLAN04-clock-reset.md) | D78/D79/D81/D82; production clock/wake/reset contracts | Assigned on main; acceptance unverified; oscillator control and POR subset of T33 |
| PLAN05 | [Dormant coprocessor and single-master boot](PLAN05-dormant-coprocessor.md) | D92-D101; T36 revision | Phase1 contracts/measurement before RTL; fast CI at Phase2/3 ends; acceptance unverified |
| T08 | [Pinned Linux environment](T08-environment.md) | None | Brief ready; commands not yet run |
| T01 | [Scaffold and CI](T01-scaffold.md) | T08 | After pinned environment |
| T02 | [Historical flight-loop CI](T02-flight-loop-ci.md) | T01, T08 | Historical workload only |
| T03 | Interconnect study | n/a | Withdrawn by D43 |
| T04 | Interconnect study | n/a | Withdrawn by D43 |
| T06 | [RISCay baseline](T06-riscay-baseline.md) | T01, T08 | Full clean gate still unverified |
| T07 | [Clocked Chisel build](T07-chisel-build.md) | T01, T06, T08 | Rewritten; direct Chisel, no async dependency |
| T05 | [Register generator](T05-regmap-generator.md) | T07 | Format fixture; actuator ABI deferred |
| T09 | [GF180 timing flow](T09-timing-flow.md) | T01, T06, T07, T08 | New brief; commands not yet run |
| T10 | [Ibex reference and harness](T10-ibex-reference.md) | T07, T08 | Pin Ibex revision and parameters first |
| T11 | [Ibex conversion](T11-ibex-conversion.md) | T10, T09 | Equivalence-checked; no changes |
| T12 | [FPU](T12-fpu.md) | T07, T09 | New design; parallel with T10/T11 |
| T13 | [F integration](T13-core-f-integration.md) | T11, T12 | Improvements only after F passes |
| S1 | [Selected core measurement](S-spikes.md#s1-core) | T13, T09, T02 | Not a core selection exercise |
| T14 | [Bus, bridge and mailbox](T14-bus-mailbox.md) | T07, T09 | Write `docs/spec/bus.md` first |
| T15 | [UART peripheral](T15-uart.md) | T05, T07, T09, T14 | User assigned standalone peripheral implementation; core optimization deferred |
| T16 | [SPI host](T16-spi-host.md) | T05, T07, T09, T14, T15 | User assigned standalone SPI controller; core optimization deferred |
| T17 | [I2C controller](T17-i2c-host.md) | T05, T07, T09, T14, T16 | User assigned next serial peripheral; controller only; PLAN05 removes the separate recovery loader |
| T18 | [Lite I2C recovery loader](T18-i2c-recovery-loader.md) | T06, T07, T09, T14 | Historical adopted block; removal assigned to PLAN05 D93 |
| T19 | [USB CDC-ACM](T19-usb.md) | T05, T07, T08, T09, T14 | User assigned adoption; source assessment must resolve vendor timing/CDC exceptions before production integration |
| T20 | [Reference SoC integration, I0–I1](T20-soc-integration.md) | T05, T07, T09, T13, T14–T19, S3 | Write `docs/spec/soc.md` first; Q15/Q16 stay open |
| T21 | [GPIO, timers and retained ADC](T21-flight-io.md) | T05, T07, T09, T14, T20 interfaces | User assigned functional implementations; no CI; D68 split timer services approved |
| T22 | [General-purpose PWM](T22-pwm.md) | D69, T21, T20 interfaces | User assigned continued RTL; generic PWM and request interface, DMA controller separate; no CI |
| T23 | [Basic DMA controller](T23-dma.md) | D25, D69, T22, T20 interfaces | User assigned continued RTL; contract review before implementation; no CI |
| T24 | [Limited GPIO output pin mux](T24-pinmux.md) | D39, D69, T21–T23 interfaces | Continued RTL; existing pads and sources, contract review before implementation; no CI |
| T25 | [Clocked lite core adoption](T25-lite-core.md) | D1, T06, T14, T18, T20/T24 interfaces | Continued RTL; pinned baseline first, reviewed machine/boot/bus contract; no CI |
| T26 | [Digital watchdog/reset supervision](T26-watchdog.md) | D70, T20/T22/T24/T25 interfaces | Continued RTL; external clocks retained, no CI |
| T27 | [Raw ADC acquisition](T27-adc-raw.md) | D69, T21 | Continued RTL; D71 approved raw production migration and register retirement; no CI |
| T28 | [Lite-first performance release](T28-boot-release.md) | T25/T26/T27 interfaces | Continued RTL; reviewed digital handoff from validated loader START; no CI |
| T29 | [Bounded QSPI command interface](T29-qspi-command.md) | Plans04/07, T28 interfaces | Continued RTL; reviewed command subset, no CI |
| T30 | [Native QSPI read path](T30-qspi-xip.md) | Plans03/07, T29 interfaces | Continued RTL; reviewed native read/arbitration contract; no CI |
| T31 | [Retained locked-image restart](T31-retained-loader-restart.md) | D73 | Withdrawn; D93 now removes the recovery loader |
| T32 | [Two-hart JTAG debug](T32-jtag-debug.md) | PLAN03; T33 interface coordination | Unimplemented; acceptance unverified |
| T33 | [Clock/reset/power controller](T33-clock-reset-power.md) | PLAN04; T32/T34 interface coordination | Remaining full reset sequencing/reason, threshold selection and retained sleep beyond PLAN04; acceptance unverified |
| T34 | [Analog interfaces/models](T34-analog-models.md) | PLAN04 interfaces | LF RC plus POR/brownout only; no internal HF; acceptance unverified |
| T35 | [SRAM macros and BIST](T35-sram-bist.md) | T32/T33 completed; coordinate T36 | Unimplemented; acceptance unverified |
| T36 | [Production boot ROM](T36-boot-rom.md) | PLAN05; T32-T35 | Production ROM implemented; current scoped evidence, final CI and D104 exception in STATUS/report |
| T37 | [Test mode and scan](T37-test-scan.md) | T35/T36; coordinate T38 | Unimplemented; acceptance unverified |
| T38 | [Chip top and pad ring](T38-chip-top-pads.md) | T35/T36/T43; T34 interfaces; current T39 evidence; coordinate T37 | Unimplemented; acceptance unverified |
| T39 | [Focused core and SoC regression](T39-core-soc-qualification.md) | Existing T13/T25 production cores, T20/T32–T34 integration; proof debt retained | D89 finite existing-regression scope; broader qualification deferred; results in STATUS/report |
| T40 | [DMA circular UART RX](T40-dma-circular-uart-rx.md) | D102; PLAN05 design changes and Phase 2 qualification; T23 | Scheduled after PLAN05 migration; UART RX only, +0.010 mm2 cap; scoped checks, no aggregate CI; acceptance unverified |
| T41 | [Reset consolidation](T41-reset-consolidation.md) | D103; completed PLAN05/T36; T33/T34/T32 | Queued on its own branch; commit independently reviewed inventory before RTL; scoped checks/no aggregate CI; acceptance unverified |
| T42 | [Lite boot-transfer latency](T42-lite-boot-transfer.md) | D104; PLAN05; coordinate T41 | Queued investigation; restore250ms maximum-image target; hardware proposal requires approval |
| T43 | [wafer.space template and PDK](T43-wafer-space-physical-base.md) | D105; post-PLAN05 production; prerequisite for T38 | Separate branch; pin/migrate/compare and logical pad top only; scoped checks; pad/SRAM decisions and acceptance unverified |
| T44 | [Reset timing and distribution](T44-reset-distribution.md) | D113/D115 | [Closed under amended acceptance](reports/T44.md#amended-closeout). PLAN06 owns non-USB follow-through. |
| T45 | [Alternate 48 MHz clock input](T45-backup-clock-input.md) | D78/D114; T43 pad map; T37/T38/T44 physical handoff | North clock and static select pads, package boot/USB/GPIO and timing in both modes. [Report](reports/T45.md) |
| T46 | [End-to-end GPIO and USB tests at the chip pads](T46-chip-pad-end-to-end.md) | T19/T36/T43 fixtures and production OSC_IN | Primary-clock suite can run now. T45 reuses it for both clock selections |
| T47 | [Nexys Video FPGA prototype](T47-nexys-video.md) | D129, production top and T46 pad boundary | Board-specific implementation and qualification on its own branch. |
| PLAN06 | [Batched chip qualification](PLAN06-batched-physical.md) | D115/D116/D128 | Unfenced placement and routing from the saved PDN checkpoint, measured reset ECO if needed, functional package tests and retained-current estimate. |
| S2 | Interconnect study | n/a | Withdrawn by D43 |
| S3 | [Memory](S-spikes.md#s3-memory) | T02, T07, T08 | Modeling can precede S1 |
| S4 | [Latency/test](S-spikes.md#s4-latency-and-test-access) | S1, T08, T09 | Architecture approved; coverage unmeasured |

## Evidence inherited from initial planning

The original plan reports a successful RISCay Python baseline and firmware
bootstrap and historical flight-loop reproduction.
Those results were not rerun by PLAN01. Maven Central blocked the original
Scala/build verification. The historical QEMU off-by-one issue remains T02's
work; no test failure was fixed by editing this plan.

All newly specified commands in T07-T14, T20 and S1-S4 are explicitly unverified until
those tasks run. A written acceptance command is not an implemented tool.
Missing tools cannot be skipped to claim success.

## Remaining implementation order

[PLAN06](PLAN06-batched-physical.md) works from the production chip after T45.
D115 closes T44 and transfers non-USB reset timing to its physical batch.
T37 scan scope and S1/Q16 remain user decisions under D116.

D88/D89 place the finite T39 existing-regression campaign before T38 acceptance;
broader ISA/ISS and coverage work remains deferred. Existing T32/T33
implementation and T34 model evidence retain their
recorded exceptions; T39 does not require their deferred proofs to close first.
Then T35/T36, followed by T37/T38, replay affected T39 checks after their changes.
Each ends with the single production top and existing system tests.
PLAN05 revises T36 to one performance ROM with explicit lite release; D93
removes the loader and D94 removes general toMain. Analog layout/extraction, board/silicon work and complete stage
application/FPGA acceptance need later briefs; no implicit new work is assigned.
T31 is withdrawn. D18 and chip-to-chip work remain deferred.

## Stallion flight firmware

F01 measures fit before implementation commitments. F01–F07 use simulated inputs and the Nexys Video, with production RTL covering unwired interfaces. F08 collects physical qualification as equipment becomes available. Effort estimates assume one engineer. The [flight plan](../17-flight-firmware.md) contains the budgets and outstanding decisions.

| Brief | Depends on | Estimated engineer-days |
| --- | --- | ---: |
| [F01 Prove firmware timing, RAM and recorder throughput](F01-resource-proof.md) | Assignment; FW9/FW10 planning directions approved | 4–7 |
| [F02 Build the independent Stallion model and replay suite](F02-plant-replay.md) | F01 for firmware use | 4–7 |
| [F03 Integrate scheduled I/O on the production HAL](F03-runtime-drivers.md) | F01 | 5–8 |
| [F04 Qualify estimation, control and nine outputs](F04-estimation-control.md) | F01–F03 | 6–10 |
| [F05 Qualify failsafes, calibration and recovery](F05-safety-config-storage.md) | F01, F03, F04 | 4–7 |
| [F06 Qualify ground-only dormant and wake](F06-dormant-watcher.md) | F01, F03, F05 | 2–4 |
| [F07 Verify flight behavior on FPGA with simulated inputs](F07-fpga-hil.md) | F02–F05, F06 for dormant | 4–7 |
| [F08 Qualify silicon and expand the flight envelope](F08-silicon-flight.md) | F01–F07; equipment by bench, silicon and flight stage | 3–6 plus weather/site windows |

## Writing a new brief

State goal, Read first, inputs, May change, deliverables, executable acceptance
checks and stop conditions. Mark commands not yet run as unverified. Keep new
RTL clocked Chisel with independent tests, formal negative controls and T09
timing. Upstream verification counts only for modules formally proved
equivalent to the pinned upstream source; never for changed or new logic.
