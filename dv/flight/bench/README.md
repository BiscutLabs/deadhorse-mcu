# F01 read-only bench flash

The unified FW14 FPGA target has one 32 KiB local SRAM for instruction fetch, CPU data and DMA. The boot profile reserves the top 2 KiB. The [target firmware](../../../sw/flight/resource-proof) and the host verification tools in this directory share a native reference for the control computation.

This fixture stands in for the absent JA flash module. Its image contains the ordinary directory and CRC-covered ABI3 bundle. The bench build adds the fixture outside the routed T47 SoC. J13 carries the application data. The reader accepts mode-0 single-lane status (05) and aligned 24-bit read (03) commands. Status is ready; unknown commands and erased or out-of-range locations return FF. Deselect aborts the frame. All state uses an existing board clock. DQ1 is replaced at the receiver while CS0 is driven low; the fixture has no pad driver. The model supports the four-byte reads used by the boot ROM. Estimate: 64 KiB × 8 bits = 524,288 storage bits before synthesis optimizations. The qualification and image are bench-specific.

## Reproduction

Use a fresh directory beneath `build/flight/F01`. The commands below assume the T47 production-final release and the production map/headers prepared by `dv/soc/prepare_production.py`.

```powershell
New-Item -ItemType Directory build/flight/F01/board-run
python tools/env/run.py run -- python3 dv/flight/bench/prepare.py build/flight/F01/board-run --rx-after-start
python tools/env/run.py run -- python3 tools/sbt.py 'set hw / Test / unmanagedSources += file("/work/dv/flight/bench/BenchNor.scala")' 'hw/Test/runMain deadhorse.flight.EmitBenchNor /work/build/flight/F01/board-run/emit'
Push-Location build/flight/F01/board-run
vivado -mode batch -source ../../../../dv/flight/bench/graft.tcl -tclargs emit ../../../t47/production-final/routed.dcp ../../../t47/production-final/nexys-video.bit
Pop-Location
```

With SW0 low, program the resulting qualified image using the existing volatile programming script. From the build directory run `vivado -mode batch -source ../../../../fpga/nexys-video/bringup/program.tcl -tclargs flight-bench.bit`. From the repository root run the following with the actual J13 port.

```powershell
python -B dv/flight/bench/board_run.py COM3 --expected build/flight/F01/board-run/board-app/expected.json --output build/flight/F01/board-run/capture.json
```

The application waits for a host challenge at 921,600 baud. Two timer events per millisecond release a recorder frame and an IMU read. The fixed-point test uses six deterministic synthetic inputs, with all actuator drivers disabled. The host checks the 384 recorder bytes, nonce, CRC and computed output digest against a native replay. For the 500 Hz hard-float trial, add `--profile float` to preparation in a fresh build directory. It runs six controls with 12 IMU reads, 24 timer interrupts and 768 recorder bytes. Use the same programming and capture commands with that directory.

The timestamp interval includes descriptor programming, filling the FIFO and observing the channel go idle. Firmware checks terminal completion, remaining count, end address and SPI events for each read. This bounds the time to the earlier SRAM write conservatively. A larger measured upper bound leaves the exact write time unresolved.

## Sustained wire test

Prepare a fresh fixed-point build with `--rx-after-start --stream-frames 600000`, then run the same image build, qualification and volatile programming steps. Preparation also generates the native control digest for every release. Run from the repository root, substituting the new build directory and J13 port.

```powershell
python -B dv/flight/bench/stream_run.py --port COM3 --expected build/flight/F01/wire-run/board-app/expected.json --output build/flight/F01/wire-run/capture.json
```

The capture takes about ten minutes. Each 64-byte record contains a known 48-byte payload, a sequence number, the 32-bit main-cycle timestamp, the latest published control digest and an IEEE CRC-32. The host checks every record, handles the cycle counter wrapping, compares each publication with the native trace and checks the final challenge and timing receipt. An interrupt can sample the prior publication while the next control job is still within its deadline. The receipt counts such records. The host preserves the raw wire bytes and reports the command-to-receipt wall time separately from the rate computed from the board clock. Choose fresh output paths for each capture.

Add `--queued-slow` when preparing a stream image to put every record through the 256-byte staging area and rotating 2,048-byte queue. This version also charges the four modeled slow-service allocations (650 foreground cycles per control release). Its reported maximum release time includes those jobs. The board still uses deterministic samples and leaves the two unwired UART receivers disabled. The companion production-RTL test covers sensor startup and concurrent input traffic.

After a completed run, the firmware waits to replay its final receipt. For another full capture, cold-boot the qualified image again with SW0 low. To repeat verification offline, use `--captured-wire capture.wire --nonce <value-from-receipt>` in place of `--port COM3`, keep the same expected reference and select a fresh JSON output.

## Unified 32 KiB FPGA image

Build the base with `py fpga/nexys-video/build.py --main-sram-kib 32 --placement-reference build/t47/production-final/nexys-video.bit --output build/flight/F01/unified-base`. The qualified T47 release supplies the starting placement. The build synthesizes the 32 KiB design from its own RTL and ROM and verifies its routed checkpoint. Generate the bench flash for a fresh run and attach it to that qualified base. The example reuses the emitted `BenchNor` from the first build recipe.

```powershell
$run = "build/flight/F01/unified-run"
py tools/env/run.py run -- python3 -B dv/flight/bench/prepare.py $run --rx-after-start --stream-frames 600000 --queued-slow --unified-sram
Push-Location $run
vivado -mode batch -source ../../../../dv/flight/bench/graft.tcl -tclargs ../board-run/emit ../unified-base/routed.dcp ../unified-base/nexys-video.bit --unified-sram
vivado -mode batch -source ../../../../fpga/nexys-video/bringup/program.tcl -tclargs flight-bench.bit
Pop-Location
py -B dv/flight/bench/stream_run.py --port COM3 --expected "$run/board-app/expected.json" --output "$run/physical.json"
```

The unified probe executes code above the former 16 KiB boundary, checks low/high data independence, transmits a marker across the boundary with DMA and receives SPI data into high memory. The on-board sensor input is simulated. The J13 capture verifies the marker, control records and final challenge response.

Once the base routed checkpoint exists, an optional trailing `--await-base-release` lets Vivado implement the bench flash while the base undergoes qualification. Before writing the bench bitstream it verifies the base release receipt, the routed bench checks, and the hashes of the firmware, flash initializer, emitted peer and base checkpoint.

## Historical 16 KiB plus CPU-only expansion

From the repository root, choose a fresh build directory. Reuse the verified T47 checkpoint and the emitted `BenchNor` from the reproduction above.

```powershell
$run = "build/flight/F01/ram32-run"
New-Item -ItemType Directory $run
py tools/env/run.py run -- python3 -B dv/flight/bench/prepare.py $run --rx-after-start --stream-frames 600000 --queued-slow --runtime-ram
py tools/env/run.py run -- python3 tools/sbt.py 'set hw / Test / unmanagedSources += file("/work/dv/flight/bench/BenchRuntimeRam.scala")' "hw/Test/runMain deadhorse.flight.EmitBenchRuntimeRam /work/$run/runtime-emit"
Push-Location $run
vivado -mode batch -source ../../../../dv/flight/bench/graft.tcl -tclargs ../bench01/emit ../../../t47/production-final/routed.dcp ../../../t47/production-final/nexys-video.bit runtime-emit
Pop-Location
```

After a qualified build, program `flight-bench.bit` with the existing volatile programming script. Run the stream capture above with the new build's expected file. While the board is still running the same application, read every upper word with:

```powershell
py -B dv/flight/bench/runtime_readback.py --port COM3 --expected "$run/board-app/expected.json" --receipt "$run/capture.json" --output "$run/upper.json"
```

Before control starts, the firmware writes and rereads the entire bank using a challenge-dependent pattern, checks its independence from a lower-bank word at the same offset, and tests byte and halfword writes. During the timed loop, the CPU writes one control digest per release to a 4,096-word circular history. The host rechecks the board challenge and compares the final 16,384 returned bytes with the independent workstation capture's expected ordering and the native replay of the same control code. All actuators stay disabled.

For link experiments, place uninitialized CPU-owned objects in `.fpga_runtime` with `--defsym=f01_runtime_ram=1`. The application initializes these objects. `capacity.py` relinks the integrated fixed-point workload and checks both memory windows and two expected linker rejections. See the [measured layouts in the F01 report](../../../docs/plan/tasks/reports/F01.md#32-kib-prototype-and-autopilot-capacity).

The formal fixture checks byte preservation at an arbitrary observed word and pass-through of other responses. The reference starts tracking a word after initialization. Inputs, byte masks, fabric responses and observed address are arbitrary. One grant-free edge follows every accepted request, matching the single-outstanding production bus. Physical timing and the board readback exercise the implementation separately. Reproduce with `python3 -B dv/flight/bench/formal/check.py build/flight/F01/ram32-formal` in the pinned environment.

J13 connects the recorder stream to the workstation. The separate RTL diagnostic drives both receiver inputs and models the IMU at its pins. Durable recording still requires reading back the external recorder's storage after flush and power-cycle.
