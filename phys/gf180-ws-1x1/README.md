# gf180-ws-1x1

GF180MCU wafer.space physical base. D110 supplies the pad-readback contract;
D111 supplies actual compact LF/POR layouts. Scoped logical/pad boot and
pre-global-placement floorplan/padring/PDN checks pass. Complete analog and
chip electrical/physical signoff remains separate; area allowances never
substitute for real macro geometry.

`template.lock.json` pins the official Apache-2.0 template, selected files and
complete Nix dependency locks. `prepare_template.py` authenticates canonical Git
blobs and materializes them under `build/`, following the SRAM vendor workflow.
The retained `LICENSE` is upstream's license. Attribution is retained in the
materialized `AUTHORS.md` and source headers. Canonical upstream files remain
unchanged; local socket and simulation adaptations are listed in
`patches/README.md` and authenticated by preparation receipts.

`pdk-candidate.lock.json` authenticates the comparison inputs. The active
`pdk-lock.json` and `block-timing.json` select revision 792ef67037d74c8c51811eab3ce23cf793491296.
The selected libraries are staged under a revision-named directory, preserving
the old PDK and its receipts. Matched SoC, USB, DMA, timer and SRAM STA results
show no numerical regression; this does not qualify a physical implementation.
`tools/pdk.py` authenticates active Liberty and functional-model bytes;
`physical-views.lock.json` and `tools/physical/pdk_views.py` authenticate physical
views and reject stale prepared inputs before extraction or sealing.

The format-only USB library witness requires identical complete Liberty tokens
and cell bodies, retains the original certificate and map identities, and is
paired with the current production source-binding check. It does not relabel
an old proof. Historical PLAN03/T32 replay scripts and `tools/t13_gate.py` retain
old evidence provenance. The latter's strict configuration check needs a separate
requalification before aggregate acceptance; it has not been waived or run here.

`pad-map.yaml` assigns every production signal. D114 uses both north analog
bond sites for input receivers. Site 0 carries EXT_CLK_IN and site 1 carries
the static CLK_SRC_SEL board strap. All signal sites are assigned.
The approved library and SRAM inventory are D109; D110 supplies the explicit
pad-readback contract. `chip_core.sv` binds the existing production SoC to the
template chip_top socket through the documented D114 patch; `chip_pad_feedback.sv` implements legal
IE/OE controls and local feedback. These are combinational pad-boundary glue,
the narrow D105 SV exception, not new peripheral logic or clock crossings.
Status observations remain kept internal nets; LF/POR and supply connections
remain in the production core. No debug/test input is tied off at this boundary.

`prepare_chip.py` authenticates template sources, applies the two-receiver
patch, replaces the example core socket and records input/output hashes. Its simulation
option exposes the existing named analog-model stimulus through fixture-only
ports; those ports are absent from production. See [patch list](patches/README.md).
`prepare_fit.py` combines that copy with the current SRAM inventory, explicit
3.3V libraries and actual D111 analog views. The completed physical smoke is
limited to synthesis, floorplan, pad ring and PDN; global placement stays T38.
`check_fit_checkpoint.py` authenticates reuse of the completed synthesis state
and unchanged logical inputs when refreshing physical abstracts. The exact
four-pin analog supply-alias binding and local PDN adaptation are recorded in
the patch list. All physical artifacts remain under build.

Scoped pad checks live in `dv/`. The Boolean proof is exhaustive and has no
assumptions; the four-state test exercises the original foundry model, including
external contention and open-drain release. The boot simulator's compatibility
view changes four unsupported resistive pull primitives only under enforced
PU=PD=0, where both original and replacement contribute Z. It is build-only,
authenticated, and checked with the same Icarus cases. No physical vendor view
is modified; strength, specify timing and electrical equivalence are not claimed.

`physical-env.lock.json` pins the Nix bootstrap and template flake. The measured
toolchain reports LibreLane v3.1.0.dev3. `Physical.Dockerfile` records the build
recipe but has not itself been built; the measured flow uses the cached image
from the authenticated bootstrap. The D114 physical and logical adaptations are
listed in [patches/README.md](patches/README.md).

Run in the pinned environment (prefix Python commands with
`python tools/env/run.py run --`):

```text
python phys/gf180-ws-1x1/prepare_template.py --source build/t43/upstream --output build/t43/template02
python phys/gf180-ws-1x1/compare_pdk.py --old build/physical/pdk --new build/t43/pdk-candidate --mapped build/t42/timing01/map/canonical.json --output build/t43/comparison03
python phys/gf180-ws-1x1/test_compare_pdk.py
```

The source checkout must match the full lock revision; output directories must
be new. Comparison reports file hashes, cell/LEF inventories and pinned SRAM
view identity. Missing baseline corners or used definitions fail closed.
Text identity does not replace timing, electrical or physical qualification.

For the D114 package tests, prepare the production SoC map and T36 ROM as
described in [the boot ROM report](../../docs/plan/tasks/reports/T36.md).
With the pinned template checkout and pad libraries available, use fresh
output directories for preparation and each simulation:

```text
python phys/gf180-ws-1x1/prepare_chip.py --source build/t43/upstream --simulation --output build/t45/chip-sim
python phys/gf180-ws-1x1/dv/pad_boot.py --chip build/t45/chip-sim --output build/t45/clock-boot
python phys/gf180-ws-1x1/dv/pad_e2e.py --chip build/t45/chip-sim --output build/t45/clock-application
```

The first simulator exercises ROM UART recovery and clock faults. The second
builds a flash application, boots it normally and checks firmware GPIO echo
and a complete USB device-descriptor transfer with each oscillator selected.
The board drives the clock, select and reset pads and observes the GPIO, UART
and USB pins. Both commands write their receipts under the requested output.

### Reproduce the T46 primary-clock baseline

From a clean checkout build the pinned image with `python tools/env/run.py build`.
The following preparation commands use the pinned Linux environment, with the
repository as the working directory. For a single command, prefix it with
`python tools/env/run.py --network bridge run --`. Network access is needed
for uncached template, PDK and Scala dependencies.

```sh
python hw/vendor/riscv_dbg/prepare.py
python hw/vendor/usb/prepare.py
python dv/soc/prepare_production.py
mkdir -p build/t46 build/t43/pdk-candidate
git clone --no-checkout https://github.com/wafer-space/gf180mcu-project-template build/t46/upstream
git -C build/t46/upstream checkout --detach "$(python -c 'import json; print(json.load(open("phys/gf180-ws-1x1/template.lock.json"))["revision"])')"
python - <<'PY'
import hashlib, json, subprocess
from pathlib import Path
archive = Path("build/t43/pdk-candidate/gf180mcu_fd_io.tar.zst")
pin = json.loads(Path("phys/gf180-ws-1x1/pdk-lock.json").read_text())["archives"][archive.name]
if not archive.exists():
    subprocess.run(["curl", "-fL", "--retry", "2", "-o", str(archive), pin["url"]], check=True)
if hashlib.sha256(archive.read_bytes()).hexdigest() != pin["sha256"]:
    raise ValueError("FD_IO archive does not match the pinned PDK")
model = "gf180mcuD/libs.ref/gf180mcu_fd_io/verilog/gf180mcu_fd_io.v"
subprocess.run(["tar", "--zstd", "-xf", str(archive), "-C", str(archive.parent), model], check=True)
PY
python phys/gf180-ws-1x1/prepare_chip.py --source build/t46/upstream --simulation --output build/t46/chip
```

Run the suite from the host with a fresh output directory:

```sh
python tools/env/run.py --network bridge run -- env COURSIER_CACHE=/work/build/env/cache/coursier python phys/gf180-ws-1x1/dv/pad_e2e.py --chip build/t46/chip --output build/t46/final-primary --primary-only
```

The suite checks the pad map and pad cell, runs ROM recovery with the
GPIO1 strap high and boots the GPIO/USB flash bundle with the strap low.
It repeats the application after cold restart and tests the GPIO and USB
faults in separate binaries. Omit `--primary-only` to replay the positive
application on the backup clock as well. The top-level `result.json`
links the child receipts by hash. `simulation/result.json` records the UART
frames and the GPIO/USB wire observations for each epoch. An existing
simulation can be checked again using `dv/verify_pad_observations.py` with
the simulation directory and the same clock selection.

See the [pad-readback proposal](../../docs/spec/t43-pad-readback-decision.md)
and [T43 report](../../docs/plan/tasks/reports/T43.md) for remaining work.

### Paired-image boot challenge

After building the T46 simulation above, the following command reuses its
hash-verified Verilated package model and the existing NOR peer. It builds
the performance and lite firmware and relinks the test host.

```sh
python tools/env/run.py run -- python3 phys/gf180-ws-1x1/dv/pad_challenge.py --output build/plan06/pad-challenge --workers 5
```

On both primary and backup clock boot, the board sends a nonce through GPIO.
Performance firmware passes the nonce over the mailbox to lite. Lite returns
a rotated nonce combined with a word unique to its loaded image. The board
observes the reply through the pads and checks that the serial NOR supplied
every byte of both images. Three controls substitute the other clock
fixture's lite image or flip one instruction bit, retaining valid boot CRCs.
Each must fetch both images and fail specifically on its returned value.
The receipt reports functional package behavior. Routed-netlist SDF checks
require a completed route and an independently qualified timing simulator.
