# T47 Nexys Video FPGA prototype

## Goal and inputs

Deploy the production Deadhorse digital logic on the Digilent Nexys Video Artix-7
XC7A200T-1SBG484C under D129. Read [one production top](../16-soc-integration.md),
[timing rule 6](../14-timing-design-rules.md), [CDC](../../../hw/lib/CDC.md),
[T46](reports/T46.md), the [pad map](../../../phys/gf180-ws-1x1/pad-map.yaml)
and [boot contract](../../spec/boot-rom-proposal.md). Work on a dedicated branch.

## Board specification

Digilent specifies a 100 MHz oscillator on R4, J13 USB-UART (V18 FPGA RX,
AA19 FPGA TX), and the active-low CPU reset on G4 (1.5 V). User buttons
are active high. LEDs use a 2.5 V bank. JA/JB/JC use fixed 3.3 V. JXADC,
switches, user buttons and the FMC LA banks use VADJ. The four Pmod headers
each expose eight signal positions. The FMC LPC exposes 34 LA pairs.
VADJ defaults to 1.2 V. Disable its regulator, select 11 for 3.3 V, then
enable and wait for the supply to settle before driving attached I/O.
Verify the actual mezzanine supports 3.3 V before powering it. Use only the
standards appropriate for each bank. These figures are manufacturer specifications.
[Reference manual §§1,5,6,9–11](https://digilent.com/reference/_media/reference/programmable-logic/nexys-video/nexysvideo_rm.pdf)
and [Digilent master XDC](https://github.com/Digilent/digilent-xdc/blob/master/Nexys-Video-Master.xdc).
AMD lists this device in [Vivado Standard](https://docs.amd.com/r/2025.2-English/ug973-vivado-release-notes-install-license/Supported-Devices).

## May change and deliverables

Board wrapper, technology leaves, XDC, batch Vivado flow, bring-up scripts
and README belong under `fpga/nexys-video/`. Add the FPGA Chisel emitter,
FPGA clock-gate target, narrowly scoped repository checks, tests, decision,
task registration and report. Reuse the unmodified physical chip_core and
chip_pad_feedback sources with DEADHORSE_PAD_TEST. Emit SocAnalogModelTest
using production maps and ROM, behavioral analog interfaces and masked
synchronous SRAM. Preserve every ASIC emission byte. Synthesis excludes
simulation-only assertions. Generated files belong under build/.

## Acceptance

1. Compare all production EmitSoc output relative names and bytes before and
   after. Check the FPGA module allowlist and compare the build inputs against
   fresh emission. Demonstrate detection of a substituted design module and
   a modified emitted file.
2. Exercise each used technology binding against its digital contract.
   Check gated-clock edges, reset, memory latency/byte enables, pad feedback
   and analog-model inputs. Preserve divider logic and cycle timing. Use a
   BUFG on its output and BUFGCE for gates. Model power-on, brownout and button
   reset; use normal clock, AON and POR straps and the production BOOT_MODE sampler.
3. Document package pins and bank voltages for UART, JTAG, flash, IMU SPI,
   GPIO/wake, native USB, PWM and remaining pins. Account for unused signals.
   Provide a switched full-speed USB pull-up, series resistors and conditioned VBUS.
4. Audit the crossing inventory. Constrain the related 48 MHz and 8 MHz clock
   family, nominal 32 kHz AON, 1 MHz POR reference and external TCK.
   Bind synchronizer attributes, Gray bus delays and asynchronous input exceptions
   to actual endpoints. Document the non-dedicated TCK input route.
5. Run Vivado synth, opt, place, phys_opt, route and bitstream. Record version,
   utilization, setup/hold, clock interactions, CDC, methodology and DRC.
   Fail on negative slack, unconstrained clocks/endpoints, inferred latches,
   combinational loops, non-global clocks except the TCK exception, and
   critical CDC/methodology findings without inventory-backed waivers.
   If Vivado is unavailable, deliver the flow, Yosys synth_xilinx estimate
   and exact Vivado hand-off.
6. Run Verilator through top.sv with simulation-only clock primitives. Replay
   UART recovery boot, GPIO echo, POR, warm resets, deep sleep/button wake and
   USB enumeration. Record commands, timings and expected responses. FPGA
   initialization gives functional evidence only.
7. Supply scripts and expected observations for lock/heartbeat, recovery and
   firmware banner, GPIO, two-hart OpenOCD debug/memory access, Pmod QSPI boot,
   deep sleep/wake, Pmod native USB CDC, IMU identity/PWM and UART flight HIL.
   The board owner runs the hardware checklist.
8. Run repository CI and independent review. Report swap contracts, ASIC hashes,
   board pins, utilization/timing/CDC, simulation, hand-off and deferrals.

## Stop conditions

Stop for a decision if a design behavior or byte of ASIC emission must change,
the board pin allocation fails, the shared pad boundary cannot be reused, or
divider hold/skew requires a new clock source. A PLL replacement for the divider
requires an ASIC equivalence argument and approval. Keep PLAN06 separate.
