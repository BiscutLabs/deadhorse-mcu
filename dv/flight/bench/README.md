# F01 read-only bench flash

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

The application waits for a host challenge at 921,600 baud. Two timer events per millisecond release a recorder frame and an IMU read. The fixed-point test uses six deterministic synthetic inputs, with all actuator drivers disabled. The host checks the 384 recorder bytes, nonce, CRC and computed output digest against a native replay. The timestamp interval includes descriptor programming, filling the FIFO and observing the channel go idle. Firmware checks terminal completion, remaining count, end address and SPI events for each read. This bounds the time to the earlier SRAM write conservatively. A larger measured upper bound leaves the exact write time unresolved. These bench measurements omit the external sensor, the two unwired UART RX inputs and nonvolatile recording media.
