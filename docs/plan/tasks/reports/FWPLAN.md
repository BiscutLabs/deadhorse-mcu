# Stallion flight firmware planning

## Outcome

The flight plan and eight unassigned briefs incorporate the approved SPI and recorder decisions. Documentation verification is complete.

## What changed

Added [plan 17](../../17-flight-firmware.md), its decision table and [F01–F08 briefs](../README.md#stallion-flight-firmware). Updated the plan and brief indexes, STATUS, the peripheral plan and the system-test model. F01, F03, F05 and F07 specify the loaded SPI and recorder checks. Scope is documentation only.

## Checks run

- Host Python read the Markdown task and plan files, resolved relative file links, verified that both indexes contain each brief, checked line endings/trailing whitespace and summed the budget rows from the actual tables. Result: `PASS: local links, eight indexed briefs, whitespace, both CPU columns, float fallback and SRAM totals`.
- Independent repository review checked SPI divisors, QSPI transactions, the ROM ABI, watchdog scope, timer-bank allocation and logging arithmetic. Review of the draft identified the need to retain 1 kHz services at fallback, specify calibration checks and separate FPGA watcher tests from silicon power qualification. These corrections are in the draft.
- The firmware timing and recorder acceptance tests are specified for future implementation. No new firmware measurements were made.
- The first fast CI run (`python3 tools/ci.py --output build/fwplan/ci01`) rejected its snapshot because the documentation changed during the run. The receipt retains this result.
- The follow-up fast CI entry point for the updated documents is `python3 tools/ci.py --output build/fwplan/ci02`. Fast CI passed all 32 active checks with 12 existing deferrals. The full tier was not run. The separate evidence audit lists usb:packet, usb:sampling, usb:physical. Firmware acceptance remains future work.

## Numbers

On base 869c12a, no new performance measurement. The historical 4,350 and 9,007 worst observed cycles are linked with the original command and revision in plan 17. Estimated fixed-point frame headroom is 8,000 − 7,360 = 640 cycles at 1 kHz. Estimated application SRAM headroom is 14,336 − 13,376 = 960 bytes against the ROM ABI. Both use assumed spending limits that F01 must test.

## Deviations from the brief

None in scope. FW9 and FW10 record user approvals on 2026-12-02. The stack, loop rate, estimator and flight envelope remain proposals.

## Open issues

The ≥4 MHz SPI requirement remains open on the existing 1.333 MHz port. F01, F03 and F07 must time the 14-byte read against <150 µs under concurrent load. The recorder model, medium and wiring await qualification. The original plan assigned physical readback to F01/F05/F07. FW13 subsequently assigned wire capture, modeled persistence and digital deadlines to the prototype phase, with real-media readback in F08. Other F01 work includes cold placement, boot integrity and memory fit.
