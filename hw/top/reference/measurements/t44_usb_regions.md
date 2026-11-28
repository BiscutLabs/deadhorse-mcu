# T44 regional USB reset mapping

The regional map takes the authenticated distributed SoC as its parent. It partitions the ordinary and mixed-logic async-pin loads of the two source-bound USB release flops by position on the recorded placement. A reset synchronizer's two stages stay together. The original release serves one group. The remaining groups use copies with the same Liberty cell, D, clock and asynchronous reset. A group may also need copies of existing reset logic. The checker verifies their input polarities, side inputs and output functions through to each reassigned RN or SETN. All original functional pins, ports and net aliases are preserved.

## Reproduce

Extract the parent coordinates in the pinned wafer.space native environment. The program checks the exact parent ODB and map, including the renamed cadence flops. Its output can be compared byte for byte with the original geometry directory used by the mapper.

```sh
openroad -python -exit hw/top/reference/measurements/t44_usb_region_geometry.py \
  --output build/t44/usb-region-geometry-replay
```

Run the remaining commands in the pinned repository RTL environment at its root. Each output directory must be fresh.

```sh
python3 hw/top/reference/measurements/t44_usb_region_map.py \
  --output build/t44/usb-regional-map

python3 hw/top/reference/measurements/t44_usb_region_consumer.py \
  --map build/t44/usb-regional-map chip \
  --assembly build/t43/chip-elaboration03/design.json \
  --fresh-emit build/t44/handoff01/emit --output build/t44/usb-regional-chip

python3 hw/top/reference/measurements/t44_usb_region_consumer.py \
  --map build/t44/usb-regional-map screen \
  --base build/t44/handoff01 --usb-reference build/t44/usb-map03 \
  --screen-name usb-regional-screen
```

Use the consumer's `validate` command to check a map alone. The consumer reproduces both the canonical JSON and Verilog with pinned Yosys, repeats the projected circuit check and authenticates the mapping on entry and exit. Check the standalone USB reference argument against the original integration screen command. It must contain the matching mapped wrapper and certificate named by the island receipt.

## Use the map in placement

The derivative's `result.json` binds the checksum of `usb-region-members.json`. This file supplies every new mapped cell and the exact release-cell and sink-pin membership of each group, including the original release. `regions.json` also gives the source-level release role, physical names, new gates and origins, original drive-strength variants, and coordinate bounds for the parent. The physical placement step must measure membership, distances, timing and electrical behavior on its new database.

The measured run in `build/t44/usb-regional-map03` checked 453 async pins, 20 groups, a maximum of 24 pins, and eight affected synchronizer pairs. It introduced 18 release flops and 15 simple gates. The mapped Yosys area rose from 3.498508 to 3.500145 mm², measured by `stat -liberty` in the parent and derivative `export.ys`. The checker rejected a mixed-gate side-input substitution, a foreign leaf clock and an overloaded leaf. These are digital mapping checks. The new implementation requires fresh qualification of pulse behavior, recovery/removal and electrical loading. Clock attachments and ROM repair from the previous placement carry no authorization for a new placement.

Pass `--compact` to `t44_regional_run.py` or to each individual
`t44_usb_placement.py attach` and `verify` command to reproduce the
second fence. It uses the same membership and exact reset partition.
The first fence enclosed the historical USB extent and left 53 nonmember
cells unplaceable in a detailed-placement replay before repair. The compact
rectangle covers 0.620956 mm² of available sites, measured from the global
placement. Its coordinates are (1758.40, 3328.08) to (2558.64, 4127.76) µm.
The compact detailed-placement replay passed with all 5,478 members inside
and zero movable nonmembers intersecting it. Measurement commands, state
hashes and before/after membership are in
`build/t44/regional-dpl-compact01/result.json`. The same 500 × 200 µm
displacement limits apply to both layouts.
