# Deadhorse on Nexys Video

The board runs the production digital SoC through T46's package-pad feedback
boundary. Native full-speed USB uses **JC**. **J13** is the FTDI UART0 bridge.
The on-board programming JTAG talks to the Artix configuration chain. The
Deadhorse TAP on JXADC accepts a separate external probe.
For initial deployment, connect the JTAG and J13 UART cables. Leave the
board's type-A USB HOST port disconnected from the workstation.

## Build and verify

The reloadable HIL fixture starts with empty volatile application flash. Build
and qualify its FPGA image once, then upload and verify each application over
J13. The loader requests a cold MCU reset through the same simulated brownout
input as BTNU. The normal CPU reset button still provides a warm pin reset.
The uploaded application survives either MCU reset. Reprogramming the FPGA or
removing board power clears the volatile flash. [Application packaging and upload guide](../../sw/README.md)

To build the reloadable fixture from an already qualified 32 KiB prototype,
use fresh output directories. The first command also tests the flash protocol.

```powershell
py tools/env/run.py run -- python3 -B dv/flight/gazebo/check_reload_fixture.py build/flight/F07/my-reload-fixture
py -B dv/flight/gazebo/build_board.py --fixture-emit build/flight/F07/my-reload-fixture/emit --base-bit build/flight/F01/unified-guided02-release/nexys-video.bit --output build/flight/F07/my-reload-board
```

The final programming receipt binds the routed design, pin audit and passing
fixture proof to the bitstream. If the route was built before an independently
tested, byte-identical emission finished, publish it with
`py -B dv/flight/gazebo/build_board.py --finalize --output build/flight/F07/my-reload-board --fixture-proof build/flight/F07/my-reload-fixture/result.json`.
The programming command requires the final receipt.

From the repository root use a Vivado 2025.2 command shell with Python and the
project's pinned container available. Each command creates a new output folder.

```powershell
python fpga/nexys-video/build.py --output build/t47/board01
python tools/env/run.py run -- python3 dv/soc/fpga/check.py --emit build/t47/board01/input --output build/t47/board01-sim
python tools/env/run.py run -- python3 dv/soc/fpga/memory_contract.py --emit build/t47/board01/input --output build/t47/board01-memory
```

The build prepares the production ROM, independently emits the FPGA system
twice, verifies every file and runs non-project synthesis, placement and
routing. Qualification writes the timing, clock interaction, CDC, methodology,
DRC and utilization reports beside the routed checkpoint. A successful gate
produces `nexys-video.bit`. All generated inputs and outputs live under
`build/`. Track qualification status in [T47](../../docs/plan/tasks/reports/T47.md).

The 32 KiB flight prototype uses a single main SRAM for instructions, data
and DMA. Add `--main-sram-kib 32 --placement-reference build/t47/production-final/nexys-video.bit`
to the build command and choose a fresh output directory. The reference is
the qualified 16 KiB release used for incremental placement. The new image
gets its own complete routed timing and reset checks. The
[flight firmware](../../sw/flight/resource-proof/) and
[board test procedure](../../dv/flight/bench/README.md#unified-32-kib-fpga-image)
describe the 30 KiB application window and the two-cable test.

The build reopens that checkpoint for the memory and clock-crossing checks.
`qualification/result.json` lists outstanding findings by both clocks,
rule, launch pin and destination pin. Each check uses the implemented
logic and routing. The original Vivado CDC report remains available.
To repeat physical qualification on an existing route, use a fresh output
directory in the same Vivado command shell.

```powershell
python fpga/nexys-video/qualification/check.py build/t47/board01/routed.dcp build/t47/board01/cdc.rpt build/t47/board01-recheck
```

The default FPGA build has four 4 KiB main SRAM banks. For the flight firmware
prototype, pass `--main-sram-kib 32` to `build.py` to build eight banks and
the matching boot ROM. Both profiles include the 2 KiB retained bank.
When independently rechecking a 32 KiB route, add `--main-sram-kib 32` to the
qualification command above. The result records the selected size in
`main_sram_kib` and checks the routed write pins in each bank.
Use the same `--main-sram-kib 32` flag with `dv/soc/fpga/memory_contract.py` to check reset, write masks and retention on the main and retained SRAM primitives in that emission.

The FPGA maps the production masked SRAM model to distributed RAM. Cold or
external reset inhibits all SRAM writes. In ordinary operation, a watchdog or
debug reset also inhibits writes. An admitted destructive self-test may write
while functional reset is held. A reset-coincident write may complete using
its original byte mask or be canceled as a whole. All other locations retain
their contents. The digital bank test checks both outcomes and injects a
wrong-row write and a partial write as negative controls. Routed write-enable,
address and data timing must also establish this contract on the device.

The external CPU reset and brownout buttons use pulse capture followed by
two stages clocked on the falling 1 MHz POR reference. This reference keeps
running during chip sleep. A captured press is held until the synchronized
level acknowledges it. The POR model samples on rising edges.

### Routed clock crossings

The build gives Vivado two short routes to adjust after routing. The
wake-demand and lite-hart availability signals can combine changes from
several registers at once. Physical hold buffers let the receiver sample
a consistent value when its clock edge coincides with the sender's. Temporary
optimization clocks are removed before the routed checkpoint is written.
Release checks restore the board clocks and verify the actual receiving
stages and their logic over every main-divider phase.

Vivado writes the detailed crossing inventory to `cdc.rpt`. For a rejected
route, generate the exact related-clock endpoint list and inspect setup and
hold for every possible phase of the restarting main divider.

```powershell
python dv/soc/fpga/crossings.py build/t47/board01/cdc.rpt build/t47/board01/ends.tcl
Push-Location build/t47/board01
vivado -mode batch -source ../../../fpga/nexys-video/phase_timing.tcl -tclargs routed.dcp ends.tcl
Pop-Location
```

`grid.csv` records both ordinary data timing and timing through asynchronous
preset/clear arcs. The divided clocks use the placed clock networks and the
board's actual edge relationships. The LF analysis includes a superset of
the real capture edges. The external JTAG clock needs an independent
synchronizer and cancellation-fence review. A positive setup value alone
cannot authorize an asynchronous preset, a write inhibit, or a FIFO crossing.

## Pin plan

Package names below come from the [Digilent master XDC](https://github.com/Digilent/digilent-xdc/blob/master/Nexys-Video-Master.xdc).
The supply selections, connector assignments and input polarity follow the
[Rev. A manual](https://digilent.com/reference/_media/reference/programmable-logic/nexys-video/nexysvideo_rm.pdf).
Each row lists pins in signal order. JA/JB/JC use fixed 3.3 V. JXADC, FMC
LA, switches and user buttons require VADJ at 3.3 V for this image.

| Function | Board connection | FPGA package pins |
| --- | --- | --- |
| 100 MHz, active-low CPU reset | oscillator, CPU RESET | R4, G4 (1.5 V reset bank) |
| Brownout, wake (AON extra 1), BOOT_MODE/GPIO1, GPIO0 | BTNU, BTNC, SW0, BTND | F15, B22, E22, D22 |
| Regulator enable, select 0/1 | VADJ controls | V14, AA13, AB17 (2.5 V bank) |
| Lock, heartbeat, GPIO0 sense, GPIO2 high drive | LD0–LD3 | T14, T15, T16, U16 (2.5 V bank) |
| UART0 RX, TX at the SoC | J13 on-board USB-UART | V18, AA19 |
| TCK, TMS, TDI, TDO | JXADC 1, 2, 3, 4 | J14, H13, G15, J15 |
| QSPI CS0, DQ0, DQ1, SCLK, DQ2, DQ3 | JA 1, 2, 3, 4, 9, 10 (SF3) | AB22, AB21, AB20, AB18, AA20, AA18 |
| IMU CS0, MOSI, MISO, SCLK, DRDY, CS1 | JB 1, 2, 3, 4, 7, 8 | V9, V8, V7, W7, W9, Y9 |
| USB D+, D−, pull-up enable, VBUS sense | JC 1, 2, 3, 4 | Y6, AA6, AA8, AB8 |
| OSC_EN, GPIO2 | FMC LA02 P, LA03 N | M18, N19 |
| Timer 0–3 | LA04 P/N, LA05 P/N | N20, M20, M21, L21 |
| UART TX1/2, I²C host 0/1 | LA06 P/N, LA07 P/N | N22, M22, M13, L13 |
| QSPI CS1, actuator 0–8 | LA08 through LA12, P then N | M15, M16, H20, G20, K21, K22, L14, L15, L19, L20 |
| AON extras 0/2 | LA13 P, LA14 P | K17, J22 |
| UART RX1/2 | LA14 N, LA15 P | H22, L16 |

SW0, BTNC and BTND connect directly through the board's series resistors.
The chip can reclaim these pads as outputs. These controls and the GPIO echo
work on a bare board. Bias unused external inputs to their documented
idle states when used by firmware. Provide pull-ups for open-drain I²C.
The normal AON, clock-source and POR-bypass selectors are strapped low.
The unused external clock inputs are tied low. All 40 bidirectional package
pads have IOBUFs. See [schematic sheet 1](https://digilent.com/reference/_media/nexys-video/nexys_video_sch.pdf).
Unused board peripherals such as HDMI, Ethernet, DDR3 and
the onboard USB host are outside this prototype.

VADJ defaults to 1.2 V. The wrapper holds the regulator off, selects 3.3 V,
then enables the regulator. The design assumes 10 ms for each startup stage.
Measure VADJ at JXADC supply pin 6 or 12 before using externally driven
JXADC/FMC signals. Use a target-sensing debug probe with a common ground.
Attach only accessories rated for the selected voltage. JTAG TCK on J14 uses
a local route into a BUFG because the assigned pin is not clock capable.
The assumed timing constraint is 1 MHz. Start the adapter at 100 kHz.

## Native USB adapter

Use a short USB device cable and a USB Micro-B device receptacle with common
ground. Route JC1 → 22 Ω → D+ and JC2 → 22 Ω → D− as a closely coupled pair.
Use JC3 to enable a 3.3 V switch feeding a 1.5 kΩ resistor to connector D+.
Bias the switch enable low while JC3 is high impedance during configuration.
The resistor must disconnect when JC3 is low. For JC4 use 5.1 kΩ from
connector VBUS to the sense node and 5.1 kΩ from that node to ground.
This gives a nominal 2.5 V sense at 5 V VBUS. Power the pull-up from board
3.3 V. Keep USB VBUS separate from the Pmod supply. Use USB-rated ESD
protection at the connector. These are adapter design values. The data pins
use 8 mA, FAST slew. JC has the board's high-speed wiring.
[OpenTitan's FPGA USB adapter reference](https://opentitan.org/book/hw/ip/usbdev/doc/programmers_guide.html#fpga-board-implementation-with-pmod)

## Bench sequence

1. After qualification, program the **volatile** FPGA and check LD0 lights
   after lock and LD1 blinks (estimated full period 2²⁴ / 48 MHz = 0.350 s).
   Keep the working directory for Vivado logs under `build/`.

   ```powershell
   Push-Location build/t47/board01
   vivado -mode batch -source ../../../fpga/nexys-video/bringup/program.tcl -tclargs nexys-video.bit
   Pop-Location
   ```

2. Set SW0 high before cold boot. On the
   J13 COM port run `python fpga/nexys-video/bringup/recovery.py COM3` (replace
   the port as needed). Expected result is a CRC-checked DH05 discovery reply.
   Host serial scripts require pySerial. CPU RESET is a warm reset. Use
   reconfiguration or BTNU to initiate a new boot epoch.
3. Build the native echo image. With power removed, install the separately
   preprogrammed SF3 on JA (image at byte offset zero). Set BOOT_MODE low
   and cold boot. The ROM selects the application, which prints
   `Deadhorse native USB echo` on J13 at 115200 8N1. LD2 follows GPIO0.
   LD3 follows after firmware drives GPIO2. This verifies flash boot and the
   GPIO loop when BTND is pressed and released.

   ```powershell
   python tools/env/run.py run -- python3 fpga/nexys-video/bringup/usb_image.py --output build/t47/usb-app
   ```

4. As a volatile alternative, connect a 3.3 V FT2232-class probe to JXADC
   including ground and target voltage reference. Use the OpenOCD interface
   config matching that probe's actual pinout. With a flat binary the script halts
   the performance hart, reads ROM, loads and verifies the program and resumes.
   To check halt/resume on both harts, boot the regression's paired
   `button.flash`, wake the cores, and omit the `-c` option. The following example assumes
   an Olimex ARM-USB-OCD-H adapter.

   ```powershell
   openocd -f interface/ftdi/olimex-arm-usb-ocd-h.cfg -c "set usb_image build/t47/usb-app/usb-echo.bin" -f fpga/nexys-video/bringup/debug.cfg
   ```

5. Plug the JC adapter into the host once the firmware is running. Look
   for a second USB device with CDC control/data interfaces and the
   prototype identity 0000:0000. If the host binds a CDC serial driver, use
   its new port, for example `python fpga/nexys-video/bringup/usb_loopback.py COM7`.
   The check must return exact binary data for seven lengths, including
   transfers spanning multiple endpoint packets. If the OS declines the
   prototype identity, capture its descriptor/driver status; OS driver
   binding and USB electrical compliance require hardware evidence.
6. For sleep/wake, flash `button.flash` emitted by the board regression.
   On cold boot monitor OSC_EN on LA02 P, wait for it to fall, then press
   BTNC. Expect OSC_EN high again and GPIO0/GPIO2 = 0/1 on completion.
   USB is detached for the deep-sleep test.

IMU identity, scoped PWM and application-level flight HIL require additional
fixtures and firmware. They are deferred from the USB-first bench session.
