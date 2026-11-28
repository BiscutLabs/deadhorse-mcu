# T46 End-to-end GPIO and USB tests at the chip pads

## Goal and dependencies

User assignment, 2026-11-28. An external tester must be able to boot the
production MCU, drive a GPIO input and see firmware echo it at a second pad,
then request and validate the USB device descriptor over D+/D−. Retain the
existing ROM UART recovery exchange as a separate boot-path check.

T46 owns the reusable suite and its baseline on the existing `OSC_IN` pad.
It can run before the T45 pinout is chosen. T45 owns wiring the backup
clock and rerunning the same cases under both selections, including with
the unselected clock stopped. Only that later replay depends on T45 hardware.

## Read first

AGENTS.md, plan 13, docs/spec/soc.md, the T19, T36 and T43 reports, the
[T45 brief](T45-backup-clock-input.md), the production pad map and
`phys/gf180-ws-1x1/dv/{pad_boot.py,pad_boot.cpp,pad_boundary.py}`.
Use the task-execution and reference-model-testing skills. Reuse the T36
boot image/NOR and gateway models, GPIO regmap, T19 USB wire-host reference
and the independently specified descriptor used by `SocI1UsbSpec`.

## Ordered work

1. Extend the existing simulated `chip_top` with its production SoC, ROM
   and pinned GF180 functional pad models. Keep test stimulus and verdicts
   at the outward-facing PAD ports. Present the test application to the ROM
   as a valid flash bundle through the external QSPI NOR model. Firmware
   configures GPIO, pinmux and USB via ordinary MMIO. Use named pad-drive,
   release, sample, reset and wait operations in the scenario. Schedule
   the external tester independently of either MCU clock source. Internal
   traces may diagnose a failure. Only external observations can pass a case.
2. Exercise the following cases. Confirm the listed pad indices against
   the approved `pad-map.yaml` at execution and record them in the receipt.

   | Case | Board-side stimulus | Required external observation |
   | --- | --- | --- |
   | UART recovery baseline | Use the existing recovery strap and UART0 request on `input_PAD[6]` | Decode the exact ROM reply on `bidir_PAD[9]` at boot and after the existing cold restart. Preserve the existing AON/POR cases. |
   | Firmware GPIO echo | Boot the app in normal mode. Drive GPIO0 on `bidir_PAD[1]` with a repeatable sequence containing both levels, changes and holds. Leave GPIO1/BOOT_MODE at its normal strap setting during boot. | Firmware samples GPIO0 and drives GPIO2 on `bidir_PAD[3]`. Check every expected level after the documented firmware response interval. Confirm release under reset using an external pull or equivalent resolved-pad check, then repeat after restart. |
   | USB device descriptor | Apply VBUS on `input_PAD[11]`. Model the board D+ pull-up switched by `bidir_PAD[36]` and the host pull-downs so the released bus resolves to full-speed idle after attach. Issue bus reset and EP0 GET_DESCRIPTOR on D+ (`bidir_PAD[34]`) and D− (`bidir_PAD[35]`). | Release the host drivers during device turnaround. Decode the on-wire response, validate PID, CRC and the complete expected device descriptor, and complete the control transfer including its status stage. |

3. Run the same positive cases against isolated faults. Misroute a GPIO
   lane at the pad adapter and require an echo mismatch. Corrupt a returned
   USB descriptor byte with a valid packet CRC and require a descriptor
   mismatch. Limit each mutation to its fixture and identify the expected
   failing assertion. A build failure, failed boot or unrelated timeout
   cannot satisfy either control. Preserve existing pad-map and pad-cell
   negatives.
4. Provide a single pinned-environment command with a fresh output
   directory, proposed as `python phys/gf180-ws-1x1/dv/pad_e2e.py --chip
   <prepared-simulation-chip> --output build/t46/baseline`. Document
   preparation from a clean checkout and image selection for recovery and
   normal boot. Record revision, pad map/model and firmware hashes, clock
   selection, stimulus seed or sequence, expected/observed transactions,
   negative-control outcomes and measured run times. Label results as
   digital package-pad simulation. Record physical or silicon coverage separately.

## Acceptance (unverified)

- [ ] An independent reviewer can reproduce the suite on today's primary
  clock. Existing pad-map, pad-boundary and UART recovery checks still pass.
- [ ] Normal ROM boot executes the GPIO/USB test image. The GPIO echo and
  complete USB descriptor transfer pass through the mapped chip pads.
- [ ] Both injected faults reach their intended checks and fail for the
  specified reasons. Expected values are independent of DUT readback.
- [ ] Publish the runnable command and evidence in
  `docs/plan/tasks/reports/T46.md`. Link it from T45 for the two-source replay.
  Report CI status and inherited failures separately from suite results.

## May change

The chip-pad simulation fixture, test firmware, independent peer models,
scoped runner and verification documentation. If a test exposes a production
defect, preserve the smallest reproducer and report it for a design fix.
Clock RTL, production pad assignments and existing acceptance limits belong
to their respective tasks.
