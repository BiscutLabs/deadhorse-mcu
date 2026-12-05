# Stallion flight bench in Gazebo

Use the Nexys Video to fly a simulated hover disturbance and Gazebo's 3D viewer to inspect what the airframe does. The simulation pauses for each sensor transaction. Every subsequent physics step uses the nine actuator pulses captured outside the MCU. A separate scripted-pilot scenario visualizes the front motors tilting forward and back. Its controls come from the workstation.

## How the two cables carry the test

The optional Nexys RJ45 transport carries live sensor and actuator datagrams.
J13 still handles application loading. The bench-specific build and qualification
instructions describe the direct cable and the production boundary check.
[Ethernet bench transport](ethernet/README.md)

```mermaid
flowchart LR
  G["PC · Gazebo Harmonic<br/>Stallion dynamics and 3D scene"] -->|body acceleration and angular rate| H["PC bridge<br/>quantize and log"]
  H -->|J13 USB–UART / signed axes and sequence| F["Nexys fabric outside MCU<br/>BMI register peer and edge recorder"]
  subgraph MCU["Production Deadhorse boundary on Nexys"]
    S["SPI host"] --> D["DMA → unified SRAM"] --> C["8 MHz RISC-V<br/>estimator and mixer"] --> T["PWM timers and pinmux"]
  end
  S -->|CS, SCLK, MOSI| F
  F -->|MISO| S
  T -->|9 pin values and 9 output enables| F
  F -->|J13 / measured widths, periods and timestamps| H
  H -->|apply 9 measured widths, step physics| G
  J["PC · Vivado"] -->|separate USB JTAG / volatile bitstream| F
```

Leave the USB JTAG and J13 USB–UART cables connected. This bench uses the board USB serial bridge on COM3. J13 connects the workstation to the fabric-side adapter. The adapter provides the simulated sensor, observes actuator pins and accepts a replacement flash image. The production ROM reads that image over SPI and boots it into unified 32 KiB FPGA SRAM. With the flight application installed, the MCU reads the BMI270 identity and status registers, retrieves a fresh burst on SPI, consumes the DMA result and publishes through all nine timers. The adapter timestamps the transactions with its own clock.

## Run from the workstation

### Xbox hover and fixed-wing bench profile

Xbox flights open on a rural airfield with a marked home pad and recovery cross, runway, hangars, silos, tree lines and surrounding hills. The lower chase camera keeps the runway and horizon in view. Use `--scenery rural` to fly a scripted scenario in the same world, or `--scenery field` to select the original test field. The simulator generates the rural artwork locally in the run directory. Both scenes use the same ground collision, sensors and aircraft dynamics.

The countryside extends 2.4 km in every cardinal direction from the home pad. The rural GUI sizes its window for the display and records the OpenGL adapter reported by Ogre in `display.json`. On Windows the launcher uses WSLg Direct3D 12 through GLX when available. The airborne screenshot records the actual 3D viewport size.

The transition-capable firmware uses the `xbox-vtol` pilot source. The existing `xbox-assisted` launch command also selects this mapping when given a VTOL image. With the sticks centered and both triggers released, press A to arm. In hover, RT climbs, LT descends, the left stick moves horizontally, LB/RB yaw left/right, and the right stick orbits the Gazebo chase camera (click R3 to snap behind the aircraft). From settled hover at least 3 m above the pad, tap Y to convert. If a low-altitude press is declined, climb and settle, then tap Y once. The MCU interprets the next press using its current mode.

The Windows sampler runs in its own process and targets one controller read every 5 ms using a high-resolution timer. A stale reading at 40 ms, a disconnect or a controller identity change clears the arm latch. After fresh input returns, release both triggers and tap A again to rearm. The flight capture records the poll timestamps and the event that cleared the latch.

When sharing WSL with a CPU-intensive job, put the logical CPU range allocated to Gazebo in `build/flight/F07/gazebo-cpuset.txt` (for example, `0-9`). The launcher confines its container to those CPUs. Set `GAZEBO_HIL_CPUSET` to override the local file for one run. The run's `cpu-affinity.json` records the resulting server and GUI assignments.

During forward transition, stick authority engages as soon as forward speed reaches 8 m/s. In wing-borne flight, the left stick commands unconstrained 3D roll and pitch rates (capable of inverted flight, full vertical climbs and loops), LB/RB command rudder yaw, RT boosts forward thrust up to full power and LT reduces thrust toward idle (with hands-off 1g trajectory trim when sticks are centered). Tap Y from any attitude to roll upright, decelerate and return to hover near the current altitude. B disarms in either mode. The physical rear-motor pulse, measured hinge angles and wing load show when the aircraft reaches wing-borne flight.

The headless `vtol-script` scenario requests the same two modes using external receiver frames. It captures the measured actuator pins and drives the Gazebo plant from those pulses. `assisted-ringdown --incident-capture <original-xbox-capture>` replays the original pilot inputs and checks the measured attitude after stick release. Use `--vtol-hover` when running an assisted hover regression on the transition-capable image.

The transition profile carries simulated GPS on the bench receiver link. At a fresh fix beyond 35 m or 5 m/s on either horizontal axis, it selects a range of 1 m per position count and 0.025 m/s per velocity count. Below 30 m and 4 m/s on both axes it returns to the fine range. CH8 tags the scale with 0x5a6 or 0x5a5 respectively, and CH16 identifies each new fix. Pressure retains its original units. The host sends the observations through MCU UART1 and its DMA ring. The native Gazebo wing load and airspeed are recorded for the independent flight check.

### Xbox position-assisted flight

Use `realtime.py --pilot xbox-assisted --bench-release <release.json> --firmware <position-build>/board-app/slot-a.flash --output <fresh-build-directory>` with the running Nexys fixture. The interactive session defaults to 15 minutes. Use `--duration` to choose another length. The loader checks the firmware profile and image digest before the MCU boots. This mode uses independent XInput trigger axes on the Bluetooth Xbox 1708.

| Control | Command |
| --- | --- |
| A, both triggers released | Arm on the pad. The motors stay at idle until a deliberate climb command. |
| RT / LT | Squeeze RT to climb, LT to descend. Releasing both brakes vertical motion and holds the resulting height. Equal trigger travel cancels. |
| Left stick | Move forward, back, left or right relative to the aircraft's heading. Center it to brake and hold the stopping position. |
| LB / RB | Yaw left / right in hover; rudder left / right in fixed-wing flight. |
| Right stick / R3 | Orbit the Gazebo chase camera angle; click R3 to snap behind the aircraft heading. |
| B | Disarm immediately. |

The MCU calculates attitude, collective and horizontal corrections. Gazebo supplies independent GNSS and pressure observations over the bench receiver and IMU samples through SPI. The airframe starts with its nose pointing east. With center sticks the controller can tilt briefly to brake or correct drift. The position and speed limits of the simulated GNSS receiver are documented in the [live protocol](live.md).

### Altitude-only regression and manual collective

For simulated altitude hold, use `realtime.py --pilot altitude-script --headless --bench-release <release.json> --firmware <slot-a.flash> --port COM3 --output <fresh-build-directory>` against the running reloadable fixture. It uploads the altitude application over J13, verifies flash readback and boots the MCU. Gazebo supplies external pressure over spare bench receiver channels and IMU axes over the fixture SPI peer. All nine captured actuator outputs drive the model.

For an interactive 3D session, select `--pilot xbox-altitude` and omit `--headless`. Release RT and press A to arm. Use RT to lift off, steady the aircraft, center the left stick and tap X to request height hold. In hold, RT can be released. Left stick forward/back commands climb/descent; center it to stop and hold. Right stick commands attitude, and left/right on the left stick commands yaw. Tap X again to request manual collective, then match RT to the current thrust. B disarms. This fixture has no on-screen confirmation of MCU mode acceptance. Horizontal drift is possible.

Use Docker Desktop with Linux containers and WSLg, Python with pyserial, and Vivado on PATH. For a Linux X11 session the runner also recognizes DISPLAY and XAUTHORITY. The desktop launches the GUI by default. Use `--headless` for an unattended recording. Each command needs a fresh output directory under `build/`. The simulator image is pinned in [environment.json](environment.json). [Gazebo Harmonic GUI controls](https://gazebosim.org/docs/harmonic/gui/)

```powershell
# Physical hover with a freshly programmed board
py -B dv/flight/gazebo/run.py run --target fpga --port COM3 --bitstream build/flight/F07/my-board/flight-bench.bit --output build/flight/F07/my-hover
py -B dv/flight/gazebo/audit_capture.py build/flight/F07/my-hover

# Articulated forward and back-transition with a host pilot
py -B dv/flight/gazebo/run.py run --target plant --scenario transition --output build/flight/F02/my-transition

# Open a saved run in the 3D viewer. Press Play or drag the time slider.
py -B dv/flight/gazebo/run.py replay build/flight/F02/my-transition --output build/flight/F02/my-replay
```

Swap the sign of `--impulse` for a mirrored hover disturbance. `--swap-front` crosses the two front rotor commands between measurement and plant application. Its dynamic acceptance must fail. `--target plant` on a hover run holds the initial trim throughout and measures the uncontrolled response. `--target sil --sil-peer PATH` uses the native hover controller. `--target rtl --rtl-receipt PATH` cold-boots the RISC-V image on the production RTL and checks SPI-to-SRAM DMA and nine pins for each input. An explicit `--prefix --steps 16` records a short transport check without scoring the maneuver.

For a physical input-loss check, add `--check-input-loss`. After the final maneuver sample the PC stops sending sensor data, polls all nine output enables, then queues a fresh sample to verify the stopped firmware stays stopped. For an independent software-to-pin comparison, run the following command after the capture. It compares every pin observation with a fresh native flight-software replay of the exact same inputs and also checks the capture on the wire.

```powershell
py tools/env/run.py run -- python3 -B dv/flight/gazebo/compare_trace.py --capture build/flight/F07/my-hover --sil-receipt build/flight/F07/gazebo-sil01/result.json --output build/flight/F07/my-hover/native-comparison.json
```

## Reproduce the archival fixed-firmware experiment

The normal FPGA fixture accepts an application upload through J13 after programming.
The commands below reproduce the earlier fixed-image experiments for comparison.
[Application packaging and upload guide](../../../sw/README.md)

The existing qualified unified-memory base, its checkpoint and receipt must remain together under `build/`. The base used on this workstation is in `build/flight/F01/unified-guided02-release/`. The NOR peer is the F01 bench emission. The following commands rebuild the new parts. See the [firmware build and RTL check](../../../sw/flight/gazebo-hil/README.md) and [base and NOR preparation](../bench/README.md).

```powershell
py tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/build.py --output build/flight/F07/my-fw
py tools/env/run.py run -- python3 -B dv/flight/gazebo/check_fixture.py build/flight/F07/my-fixture
py -B dv/flight/gazebo/build_board.py --legacy-fixed-firmware --firmware build/flight/F07/my-fw --nor-emit build/flight/F01/bench01/emit --fixture-emit build/flight/F07/my-fixture/emit --base-bit build/flight/F01/unified-guided02-release/nexys-video.bit --output build/flight/F07/my-board
```

The HIL runner checks the peripheral-fixture receipt, firmware hash and bitstream identity before invoking the normal volatile JTAG programming flow. A fresh program starts each hardware episode. If the active bench image misses fresh inputs for two seconds, it stops the PWM timers and requires a fresh program.

## Evidence and timing

The hover run applies a signed body-X angular impulse after 100 frames. Left-front thrust at positive body Y produces positive roll torque. The independent sign check requires more than half the following 100 motor differentials to oppose the applied impulse. Recovery requires a final roll error within the larger of 0.5 degrees and 35% of peak, and a final mean absolute roll rate below 0.1 rad/s. These are bench scenario thresholds. Gazebo integrates at 1 ms. The bridge steps it once per fresh IMU sample and waits for complete physical PWM periods before advancing. Real-time scheduling and the loaded 150 µs SPI-to-final-DMA deadline have separate evidence in F01.

| Artifact in each capture | What it establishes |
| --- | --- |
| `trace.jsonl` | Time-matched Gazebo truth, sensor values, quantized axes, observed commands and the values actually applied to the next step. |
| `uart.wire` (FPGA) | Raw transmitted and received J13 bytes with host timestamps. The offline audit checks CRC, sequence, SPI payload, all nine output-enable bits and pulse timing against the saved trace. |
| `result.json` | Source and image identities, run mode, scenario, measured quantities, checks and any failure. |
| `recording/state.tlog` | Gazebo scene recording used by the interactive replay. |
| `response.png` and `view/stallion.png` | Hover sensor and actuator plots, and the actual rendered scene from a GUI run. |

The plant exposes IMU, pressure, magnetic field and GNSS in Gazebo. The current physical path implements the BMI270 data/status subset and nine PWM outputs. RC-driven transition, GNSS on UART, pressure/compass on I²C, durable logging and concurrent-load verification belong to the remaining firmware and HIL work. The demonstration pilot reads simulator truth; it is never linked into the flight image. The plant parameters include assumed thrust, inertia, wing coefficients and actuator dynamics. See the [model inputs and validation](model.md).

## Path to manual flight

1. **Stepped board evidence.** Qualify the routed image, run both signs of disturbance, check withheld sensor data, deliberately cross the front channels, and replay the physical output trace. Use `check_hover.py --bitstream BIT --sil-receipt JSON --port COM3 --output FRESH` for the campaign.
2. **Image benchmark.** With the flight binary frozen, passively observe retired instructions, SPI, DMA and PWM to measure the distribution and maxima of each stage, stack usage and time left per release. Do this before allocating cycles to the receiver. Record the image hash with the results.
3. **Real-time peripheral loop.** Run Gazebo continuously, apply the most recently observed physical actuator frame, and stream time-stamped IMU measurements. Give periodic MCU control and the asynchronous PC link separate clocks and sequence numbers. Drive actual receiver waveforms into the UART and check framing, pilot-input age, input loss and output-disable behavior with synthetic stick sweeps first. Record real-time factor and the tails of the latency distribution with the 3D viewer active.
4. **Xbox pilot.** Map the workstation controller to normal radio channels. Verify neutral and full stick travel, explicit arming, disarming, disconnect and reconnection on the simulated bench. The MCU owns the estimator, pilot command interpretation and mixer. An interactive result needs observed stick-to-PWM response and aircraft motion in the 3D view.

## Wall-clock bench with a modeled receiver

The real-time profile runs the plant and its IMU at 500 Hz. J13 carries separate packets for sensor data, radio data and pin observations. The fabric clocks six-axis samples into a BMI270 peer and converts each incoming radio frame to a serial waveform at the MCU's UART1 RX pin. The flight binary reads the real SPI and UART DMA buffers. Gazebo takes all nine motor and servo commands from the external PWM recorder at 250 Hz. The bridge records the sequence of the applied PWM frame with each new Gazebo observation.

```mermaid
flowchart LR
  G[Gazebo plant and IMU] -->|500 Hz IMU| B[PC bridge]
  P[Pilot channels] -->|CRSF frame| B
  B -->|J13 USB serial| F[Fabric outside MCU]
  F -->|BMI270 MISO| S[MCU SPI and DMA3]
  F -->|420 kbaud serial waveform| U[MCU UART1 and DMA0]
  S --> C[500 Hz MCU controller]
  U --> C
  C --> T[Timers and pinmux]
  T -->|Nine PWM pins and output enables| F
  F -->|J13 timestamped pulse captures| B
  B -->|Measured pulses| G
```

The scripted run starts on the ground. It sends low throttle with arm low, raises the arm switch, increases collective and exercises both signs of roll, pitch and yaw. Then it stops the receiver and attempts to reconnect with the switch high. The checks require aircraft motion, cutoff on receiver loss and continued inhibition after that reconnect. The flight profile prefills ten genuine IMU samples (20 ms) and leaves six FIFO slots empty. The 14-sample profile (28 ms) exercises the transport under a longer sensor delay. While streaming, physical FIFO-depth observations discipline Gazebo’s wall-clock pacing. The separate 60-second GUI benchmark measured a maximum Windows interarrival interval of 18.35 ms. [Plant transport](live.md) · [GUI timing](../../../build/flight/F07/live-plant-gui04/result.json) · [CRSF packed-channel specification](https://github.com/tbs-fpv/tbs-crsf-spec/blob/main/crsf.md#0x16-rc-channels-packed-payload)

```powershell
py -B dv/flight/gazebo/realtime.py --bench-release build/flight/F07/my-rt-board/gazebo-hil.json --firmware build/flight/F07/my-rt-fw/board-app/slot-a.flash --port COM3 --output build/flight/F07/my-live-flight
py -B dv/flight/gazebo/realtime_audit.py build/flight/F07/my-live-flight
```

Each run saves the raw USB bytes to `uart.wire`, the time-stamped pilot, sensor, pin and Gazebo records to `events.jsonl`, the plotted response to `response.png` and the checks to `result.json`. In the GUI profile the runner also saves a view of the aircraft. The audit independently checks RC channel packing and checksum, reconciles SPI observations with the offered sensor values and traces each active Gazebo actuator vector to measured PWM pins. The 3D forward/back transition demo above still uses the separate scripted plant pilot.

Build the reusable fixture once using a qualified unified-memory base. Its build takes hardware inputs only. To install it initially, add `--bitstream build/flight/F07/my-rt-board/flight-bench.bit` to the first live run. Subsequent runs can load a new firmware file or restart the installed application over J13. The bench flash retains its contents across MCU resets and clears when the FPGA is reconfigured or powered down. For software development without Gazebo, follow the [standalone application instructions](../../../sw/README.md).

```powershell
py tools/env/run.py run -- python3 -B dv/flight/gazebo/check_reload_fixture.py build/flight/F07/my-rt-fixture
py -B dv/flight/gazebo/build_board.py --fixture-emit build/flight/F07/my-rt-fixture/emit --base-bit build/flight/F01/unified-guided02-release/nexys-video.bit --output build/flight/F07/my-rt-board
py tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/build.py --realtime --output build/flight/F07/my-rt-fw
```

## Fly in Gazebo with the Bluetooth Xbox 1708

On Windows the live runner opens the J13 UART through the installed FTDI D2XX driver. It matches the requested COM port to the adapter's USB serial number and selects 64-byte USB reads with a 2 ms latency timer for the session. The first Windows virtual-COM run returned MCU output in batches up to 121 ms apart, which tripped the model's 100 ms stale-output cutoff. The USB settings are applied before the fixture starts. [FTDI USB transfer sizes](https://ftdichip.com/Support/Knowledgebase/ft_setusbparameters.htm) · [FTDI latency timer](https://ftdichip.com/Support/Knowledgebase/ft_setlatencytimer.htm)

Connect the controller to the Windows workstation. The runner recognizes the Bluetooth 1708 (VID `045e`, PID `02e0`) in both Windows driver modes observed on this workstation. It reads a six-axis device through WinMM. When Windows exposes an XInput gamepad, the runner checks the physical device identity and reads the triggers and sticks through XInput. A read-only check prints the active profile and pilot channels. Move a stick after starting the command to send a fresh Bluetooth report.

```powershell
py -B dv/flight/gazebo/xbox_pilot.py --slot 0 --seconds 5
py -B dv/flight/gazebo/realtime.py --pilot xbox --slot 0 --port COM3 --bench-release build/flight/F07/my-rt-board/gazebo-hil.json --firmware build/flight/F07/my-rt-fw/board-app/slot-a.flash --output build/flight/F07/my-pilot-flight
```

| Control | Effect in the simulator |
| --- | --- |
| A | Release the right trigger, release A, then tap A to arm. |
| Right trigger | Collective thrust. Raise it gradually above half to lift off. Around half balances weight in level flight. |
| Right stick | Right/left banks the aircraft. Pushing forward lowers the nose. |
| Left stick horizontal | Yaws the nose toward the stick. |
| B | Disarms. Release B and use a fresh low-throttle A press to arm again. |

The MCU stabilizes attitude. The pilot controls climb and descent with the trigger. A disconnected gamepad stops the modeled receiver traffic. A held button on reconnect cannot request arming. The default manual session lasts five minutes. Set `--duration` in seconds for a longer session or land and press B before leaving. The output folder contains time-aligned raw controller reports, decoded channels, UART bytes, pulse widths and the model trajectory.

Use `--pilot xbox-replay` to drive the same input mapper through a reproducible takeoff, stick reversals, receiver loss and reconnect sequence. This mode exercises the real FPGA with software-generated gamepad reports. The manual mode reads the physical controller throughout.
