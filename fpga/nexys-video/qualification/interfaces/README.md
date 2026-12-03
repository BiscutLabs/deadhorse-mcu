# Routed interface qualification

Run from the repository root with the pinned Vivado installation on PATH. The
report directory must be new and under `build/`.

```text
python -B fpga/nexys-video/qualification/interfaces/run.py build/t47/qualified-route/routed.dcp build/t47/interface-check
```

The runner opens the checkpoint, generates a fresh detailed CDC report, reads
primitive functions, checks first-stage fanout and clock periods, and requests
routed minimum and maximum delays for adjacent synchronizer stages. Each critical
row in `covered.json` contains source clock, destination clock, Vivado rule,
source pin and destination pin. The reported launch flip-flop must actually
drive the endpoint and pass the board's constrained maximum delay. `report.json`
records the checkpoint and checker hashes and all other critical rows.
`inventory.tsv` records the underlying primitive and timing data.

## Conditions for the reviewed interfaces

- **Debug TAP.** The FPGA constrains TCK to at most 1 MHz. The transport holds
  pending work until acceptance and holds a closed fence until both sides have
  acknowledged the epoch. Either condition keeps the AON wake request active,
  including while TCK is parked. The resulting wake indication is a synchronized
  level. The check reconstructs the implemented wake, fence and acknowledgement
  Boolean functions from LUT truth tables.
- **USB, main/AON bridge and debug reset release.** Registered reset causes must
  all permit operation to clear the asynchronous reset of either local release
  stage. For each stage the checker bounds both transition directions from every
  cause at the slow corner. The maximum delay must be shorter than the receiving
  edge spacing and the measured adjacent-stage setup slack. During an established
  reset, a change of overlapping causes can therefore expose at most one local
  edge to a transient release. Two successive local edges are required to reopen
  the interface. A genuine interval with all reset permits active starts a new
  release. Cold assertion, valid gating and independent reset sources still
  govern the service and FIFO consumers.
- **SRAM destructive test.** The main controller holds RUN until both engines
  finish. The remote engine holds its finished state until RUN drops. A transient
  decode of remote busy during an intermediate state change cannot satisfy that
  completion handshake. Main waits for both engines to release before returning
  the port. The runner checks the actual run, busy and reset paths, local release
  qualification and synchronizer isolation. The separate external TAP test
  exercises completed and interrupted March tests through the FPGA memory owners.
- **Package GPIO.** A released pad observes its external receiver. A driven pad
  observes its locally driven value. The checker enumerates both owners, output
  enables, data, polarity, capture mode and pad values. It verifies the sticky
  preset and its single synchronized consumption path, together with the slow
  maximum delay for both transitions from each package pad to its preset.
  For an external wake or IRQ, the pad is released, armed and idle before the
  external pulse. Pulse width is at least 1 µs at the pad, and the external input
  stays inactive until rearmed after clear. Polarity and mux changes require
  capture disarmed. With a fixed owner and released output the receiver reaches
  the preset through one selected logic path. A driven output changing direction
  can show a transient in local feedback as enable and data arrive separately.
  This checker does not qualify direction changes as clean external events or
  promise rejection of short pulses. See the
  [AON GPIO contract](../../../../hw/ip/aon_gpio/README.md) and
  [system integration contract](../../../../docs/spec/plan05-integration.md).
- **Ownership, boot strap and SPI.** The two output producers must be disabled
  during an acknowledged ownership change. The main acknowledgement holds its
  current value whenever either main output source drives. GPIO lanes are
  independent levels. The AON SPI MISO pin stays released while SPI owns it.
  The external boot strap is stable across reset and its first qualified AON
  sample while the output drivers are disabled. It subsequently freezes. The
  checker verifies the strap hold function and the full mux feeding each receiver.

Each run injects five checker faults without altering the design. They remove
debug wake sources, add a first-stage load, stretch a USB release path beyond
one receiving period, disconnect an event preset, and drop an expected CDC row.
The expected rejection reason is recorded in `report.txt`. The output covers
static routed evidence. Board electrical behavior and complete end-to-end
operation need their separate bench observations.
