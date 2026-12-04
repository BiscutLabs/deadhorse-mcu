# Gazebo hover bench firmware

The production boot ROM for the unified 32 KiB FPGA loads this image from a
CRC-protected slot A bundle. The image holds a fixed level-hover setpoint.
Gazebo supplies every accelerometer and gyroscope measurement. The processor
reads the samples over its SPI peripheral and runs the existing fixed-point
controller. The external plant sees only the nine actuator-pin waveforms.

## Clock and sensor contract

The bench fixture supplies the data registers of a preconfigured BMI270 at
±16 g and ±2000 °/s. Axes are body forward, left, up. Stationary level input
is approximately (0, 0, +2048) counts and zero gyro. Gyro scale is 16.4
counts per °/s. The fixture has zero sensor bias. Driver startup checks chip
ID 0x24. Each read clocks a command byte and a dummy byte before data.
The firmware polls STATUS 0x03 and, when both fresh flags are set, issues
one 16-byte read starting at 0x0c. The SPI RX DMA transfers all 16 bytes
to unified SRAM. The firmware checks the completed count, final address and
error flags before consuming the six axes. The two trailing sensor-time
bytes are transferred and reserved. Production-device initialization and
timestamp synchronization belong to the sensor drivers.

Each sample advances one 1 ms control step in simulation time. The MCU runs
at 8 MHz and the three PWM timer banks free-run at 250 Hz in board time.
These clocks allow Gazebo to wait for complete output pulses before stepping.
The stepped bench keeps CPU interrupts disabled. The separate F01 workload
measures interrupt load and contended acquisition timing.

The timers start after the first valid sample. Before that the image can
wait indefinitely, including while the GUI opens. After startup a two-second
gap in fresh samples, a transfer error or a processor trap latches the timers
off. The original stepped fixture starts a new episode by reprogramming its
volatile bitstream. The reloadable streaming fixture cold-boots an application
over J13. See the [application upload guide](../../README.md).

| Actuator pins | Pulse interpretation |
| --- | --- |
| 0, 1, 2 | Front-left, front-right, rear motor. 1000 µs zero, 2000 µs full. |
| 3, 4 | Left and right tilt. Hover is 1000 and 2000 µs, forward is 2000 and 1000 µs. |
| 5, 6 | Left and right aileron. 1500 µs neutral. |
| 7, 8 | Left and right V-tail. 1500 µs neutral, symmetric elevator and differential rudder. |

The assumed plant has mass 2.50 kg, up to 25 N per motor, front motors at
+0.12 m and rear at −0.30 m from the center of mass. Balancing weight and
pitch moment gives about 1350, 1350 and 1280 µs at hover. A positive body
roll rate calls for less left thrust and more right thrust.

## Build and production RTL check

Run these commands from the repository root. Each output directory must
be new. The firmware bundle and its SHA-256 manifest go in `board-app/`.
The bench-flash graft takes the sibling `bench-nor.hex`.

```sh
python tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/build.py --output build/flight/F07/firmware
python tools/env/run.py run -- python3 -B sw/boot/build_rom.py --main-sram-kib 32 --output build/flight/F07/rom
python tools/env/run.py run -- python3 -B dv/flight/gazebo/rtl_check.py --firmware build/flight/F07/firmware --rom build/flight/F07/rom/rom.hex --output build/flight/F07/rtl
```

To reuse a compiled unified 32 KiB `FlightIoProbe`, give its directory
using `--model`. The peer drives the external flash and sensor pins, checks
each SRAM DMA write, and times complete pulses while output-enable is high.
The independent checks use the plant's static trim and corrective roll
direction. A second check deliberately swaps the two front outputs.
The result records the image, model library and peer hashes, along with
every set of injected counts, measured nine-pin widths, and request-to-final
DMA-write cycles. Add `--stale` to run the full two-second no-data interval
on the unmodified RTL clocks. This checks that all nine OEs drop, then offers
a new sample and checks that outputs stay disabled for five milliseconds.

The optional native SIL builds the same firmware translation unit with a
host adapter for sensor data and timer compares. It shares the controller,
initial state and output scaling. The native check compares every compare
value against the measured RTL pad width for the same sample sequence.
DMA, interrupt latency and physical pulses require the RTL or FPGA targets.

```sh
python tools/env/run.py run -- python3 -B dv/flight/gazebo/sil_check.py --firmware build/flight/F07/firmware --rtl-receipt build/flight/F07/rtl/result.json --output build/flight/F07/sil
```

To compare an entire recorded Gazebo session, replay its IMU counts on the
native executable. The checker requires the same firmware identity, checks
the source trace and compares every observed channel. On the FPGA it also
reconciles the J13 capture and allows one microsecond of edge quantization.

```sh
python tools/env/run.py run -- python3 -B dv/flight/gazebo/compare_trace.py --capture build/flight/F07/capture --sil-receipt build/flight/F07/sil/result.json --output build/flight/F07/capture/native-comparison.json
```

For a live RTL session inside the pinned Linux environment, execute the
`peer_args` array in `result.json`. The process writes `READY` after
boot. Send one line of six signed decimal int16 counts in accel XYZ, gyro XYZ
order. The reply is `PWM sequence transfer_cycles p0 p1 p2 p3 p4 p5 p6 p7 p8`
with a zero-based sequence and pulse widths in microseconds. Send `quit` or
close input to stop. In RTL, time pauses while waiting for each input.
The native executable in the SIL receipt uses the same protocol and omits
the RTL transfer cycle count.

## Benchmark the deployed image

Pass `--benchmark` to the RTL check above and provide the board bundle's
firmware directory. This reuses its exact flash bytes and places observers
outside the processor. It adds a multi-axis hover workload and produces
`timing.csv` plus a benchmark section in `result.json`.

The observer times the external sample offer, the data-read routine entry,
the final DMA SRAM write, the controller call and return, the single nine-channel
timer APPLY store, and the next status-poll entry. It also records the lowest
retired application stack pointer inside the ELF's reserved stack. Cycle counts
use the main clock. Times of rising/falling output edges use the simulation's
96 MHz pin observer. Complete PWM widths arrive later than the processor's
publication because the timers adopt queued compares on period boundaries.
Where a channel retained the same width, the pulse is consistent with the new
command and cannot identify its epoch by itself.

The rate estimates allow two observed idle-poll periods for an unfavorably
phased new sample. They exclude new receiver parsing, GPS, storage and IRQ
work. The stepped binary uses all idle time polling and establishes no
real-time scheduling guarantee. Compare these numbers with the concurrently
loaded, timer-driven F01 measurements in the task report.

For a completed FPGA session the same benchmark can report chip-select
duration, external request spacing and the time to the last measured PWM
fall across all nine channels. Those intervals come from fixture timestamps
and include the snapshot polling cadence. They complement the RTL visibility
of processor execution and the final DMA SRAM write.

```sh
python tools/env/run.py run -- python3 -B dv/flight/gazebo/image_metrics.py --board build/flight/F07/capture --output build/flight/F07/capture/external-timing.json
```

## Real-time manual receiver image

The default real-time image maps RT directly to collective. Build the optional altitude image with `build.py --altitude-hold --output <build-directory>`. Its MCU estimates vertical speed and pad-relative height from the SPI IMU and timestamped pressure observations. On an accepted hold request it takes over collective. The [design](hover-hold-design.md) covers the bench sensor path, pilot controls and remaining work.

The separate `gazebo-realtime-crsf500` firmware consumes actual UART1
8N1 bytes at the 420 kbaud setting through a 256-byte circular DMA ring. A
valid CRSF 0x16 packed-channels frame updates the pilot input only after
checking its CRC. A 0x14 link-statistics frame with zero uplink quality
requests disarm. This bench implements the receiver-to-controller subset.
See the [TBS CRSF specification](https://github.com/tbs-fpv/tbs-crsf-spec/blob/main/crsf.md).

| Receiver channel | Bench behavior |
| --- | --- |
| 1 / roll | Center holds level. The endpoints command about ±17°; positive raises the left wing. |
| 2 / pitch | Center holds level. The endpoints command about ±17°; positive lowers the nose in the FLU coordinate system. |
| 3 / collective | Nominal range 172–1811. At 992 the assumed plant balances its weight. At or below 240, motor pulses are 1000 µs. |
| 4 / yaw | Commands up to ±1 rad/s, positive turns left. Center retains the commanded heading. |
| 5 / arm | Below 600 with low collective qualifies the next rise above 1400. The rise must also arrive with low collective and a fresh IMU. |

All nine pads remain disabled at boot. While disarmed, the MCU polls for
real samples and receiver bytes. After arming, timer bank 2 sets the 500 Hz
release with the bank's 4 ms wrap (channel 8) and a 2 ms output-disabled
compare (channel 10). All three banks generate phase-aligned 250 Hz PWM
for the nine physical outputs. Each active release checks the receiver,
requests fresh BMI data, runs the controller, and submits the next compares.
It spins between interrupts. The 500 Hz profile recalculates the notch and
low-pass coefficients and retunes the integration, derivative and filter
gains for a 2 ms step. The core and PWM clocks run in board time.

The 500 Hz bench profile uses a yaw-rate proportional gain of 3.5. At
the model's hover trim, tilting one front motor through a small angle
produces about 2.19 rad/s² per unit of commanded yaw torque, estimated
from 8.76 N thrust × 0.34 m arm × (π/2 × 0.15) tilt / 0.32 kg·m² inertia.
This gives about 7.7/s of small-signal rate feedback. At larger commands
the allocated tilt is limited to 13.5° and the modeled servo travels at
2 rad/s. The gain was checked against this model and its delayed IMU.

During active service the firmware stops all banks for a disarm request,
explicit link failure, missing fresh IMU (6 ms threshold), missing valid RC
(100 ms threshold), UART overrun or missed timer release. A later high arm
switch alone cannot restart the outputs. A bad CRC never refreshes the RC
timestamp. The IMU and RC thresholds are bench assumptions. On disarm, the
independent microsecond timebase remains available to supervise a new arm.
The previous set of output compares is never replayed on rearm; the MCU
clears controller history, computes a fresh frame and starts the timers.

```sh
python tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/build.py --realtime --output build/flight/F07/rt-firmware
python tools/env/run.py run -- python3 -B dv/flight/gazebo/check_realtime.py --model build/flight/F01/unified-model-final --firmware build/flight/F07/rt-firmware --output build/flight/F07/rt-rtl
```

For a fresh production RTL model, use the `--rom` path in the standalone
RTL build above, then pass its `model/` directory here. The receiver test
supplies independently serialized UART frames and BMI register replies
and measures the resulting DMA writes, timer interrupts and actual PWM
edges. It exercises roll, pitch, yaw, thrust, bad CRC, sustained back-to-back
frames, safe arming, link cut, silent receiver, missing IMU and crossed-motor
checks. Its report includes the actual NOR hash, observed peak stack,
worst measured request-to-DMA and IRQ-entry-to-publication cycles.

### Native real-time Gazebo peer

Build and check the host controller against the same receiver and estimator
functions and 500 Hz coefficient set used in the FPGA image.

```sh
python tools/env/run.py run -- python3 -B dv/flight/gazebo/check_rt_sil.py --firmware build/flight/F07/rt-firmware --output build/flight/F07/rt-sil
build/flight/F07/rt-sil/rt-sil
```

The Linux executable prints `READY`. Each stdin line gives six signed
16-bit BMI counts in accel XYZ, gyro XYZ order, followed by optional
hexadecimal CRSF bytes (up to 96). Use `-` for an empty UART interval or
`no-imu` in place of all six counts to withhold a sensor sample. Each line
advances model time by 2 ms. The response is `PWM sequence` followed by nine
active widths in microseconds. The adapter models compare adoption on a 4 ms
boundary and reports zeros immediately when the firmware disables the timer
banks. Sequence starts at zero. Send `quit` or close stdin to finish.
This host peer measures controller behavior. Use the RTL and FPGA peers for
interrupt latency, DMA timing, and physical pad waveforms.

## Bench altitude hold

Build this optional image and its Linux reference with the pinned toolchain. Upload `board-app/slot-a.flash` to the existing reloadable FPGA using the [software uploader](../../README.md).

```sh
python tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/build.py --altitude-hold --native --output build/flight/F07/altitude-app
python tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/check_altitude.py --firmware build/flight/F07/altitude-app --output build/flight/F07/altitude-check
python tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/check_altitude_faults.py --firmware build/flight/F07/altitude-app --output build/flight/F07/altitude-faults
```

The workstation supplies Gazebo pressure in ordinary CRC-validated packed CRSF frames on the existing UART1 receiver pins. CH8 carries tag `0x5a5`; CH9 and CH10 carry the low and high 11 bits of absolute pressure in sixteenths of a pascal. CH11 is an 11-bit counter that advances on fresh pressure. Repeated counts cannot renew freshness. The firmware timestamps receipt, so source and transport latency must be scored separately. This setup exercises the UART/DMA path; physical MS5611 I²C transfers and conversion timing remain a separate test.

The first four distinct stationary pad readings establish reference pressure. The pilot must explicitly disarm CH5 and idle CH3 while the IMU reports a quiet upright attitude. After an interruption the original pad datum is preserved. Four fresh, stable disarmed readings within 0.25 m of that pad reseed height and speed before another hold. CH6 low (<600) followed by high (>1400) requests hold. A rejected request requires another low-to-high edge. Entry requires centered CH7 (992 ±80), relative height ≥0.35 m, vertical speed within ±1.5 m/s, at least 0.55 normalized collective, and pressure no older than 80 ms. The upright checks include a vertical projection ≥0.92, roughly 0.5–1.5 g of projected specific force, and at most 600 gyro counts (about 37 degrees/s) on both roll and pitch. The sea-level local pressure conversion covers roughly ±20 m about the pad. These are bench design limits.

The vertical observer and controller run on a 10 ms schedule with measured time between fresh IMU updates. The observer projects accelerometer readings into world vertical and corrects height, speed and bounded bias from pressure. CH7 commands up to ±1 m/s climb with a 1 m/s² rate slew. Releasing CH7 brakes the reference to its stopping height. The controller adjusts collective while leaving the nine PWM channels available for their usual motor and servo commands. Lower CH6 to request manual flight, then match RT to the active collective within 0.055 (approximately 2.8% of trigger travel). A midband CH6 retains a pending takeover. The pressure supervisor runs on every 2 ms timer release, including releases lacking a new IMU sample. With pressure older than 80 ms it holds the last collective, while matched manual takeover is still available. At 300 ms without a matched takeover it disarms the bench. Priority disarm and the existing RC/IMU cutoffs remain active.

On the native peer, setting `DH_ALT_TRACE=1` writes sequence, microseconds, mode, target height, estimated height and last computed collective to stderr. The last three values use Q16 units (metres for height). Modes 0–4 are manual, hold, waiting for matched takeover, pressure coast and rejected entry. The nine output widths show whether motors are enabled. The existing physical recorder observes RC, IMU and PWM. Independent plant height and the response to a released RT establish hardware behavior. The independent one-dimensional test includes nominal and ±10% plant mass, pressure counter wrap, a gust, a pressure spike and a wrong-pressure-sign negative control. The fault test covers 30 timing alignments, startup with no pad datum, repeat takeoff, late pressure return, invalid counters and switch hysteresis.

## Position-assisted bench flight

Build and exercise the separate position profile in a fresh directory. The production MCU accepts its packaged image through the same J13 uploader used for altitude hold. No FPGA rebuild is required.

```sh
python tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/build.py --position-hold --native --output build/flight/F07/position-app
python tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/check_position.py --firmware build/flight/F07/position-app --output build/flight/F07/position-check
```

| Operator action | Firmware demand |
| --- | --- |
| A with RT and LT released | Arm at idle. A new positive climb demand after neutral starts takeoff when pressure, GNSS and attitude are healthy. |
| RT / LT | Climb / descend at up to 1 m/s. Release both to brake and hold height. Sustained descent while low, upright and nearly stationary at the original pad returns to idle. |
| Left stick up / right | Command forward / right velocity relative to the measured heading, up to approximately 1 m/s. The centered stick captures a braking point and holds it. |
| Right stick right / left | Command clockwise / counterclockwise yaw at up to 0.8 rad/s. Release to hold heading. |
| B | Disarm. Receiver-loss, IMU-loss and pressure deadlines remain active. Reconnect requires another deliberate arm. |

CH1/2 command right/forward motion, CH3 stays low, CH4 positive means left yaw, CH5 arms, CH6 stays high, and CH7 carries signed vertical speed. The host can test each trigger independently before arming. The MCU receives their signed difference. CH8–11 carry pressure as in the altitude profile. CH12–15 carry east position, north position, east velocity and north velocity. Values are centered on 1024 with 0.04 m and 0.01 m/s steps. CH16 identifies a fresh native Gazebo GNSS measurement at 10 Hz, wrapping from 2047 to 1. Token zero means the fix is unavailable. All bytes enter through production UART1 and its DMA ring. This trial exercises externally supplied navigation measurements. A real M10 U-Blox driver, MS5611 I²C timing and a magnetic heading reference remain separate work.

The position loop uses measured heading to rotate pilot demands into east and north, then rotates bounded horizontal acceleration back into the roll/pitch attitude request. Its velocity estimate comes from GNSS. The position observer extrapolates the most recent fix over the transport interval. At stick release it captures a braking point on each axis. For measured velocity v in m/s, the signed offset in metres is 0.50v + 0.50v × min(|v|, 1.5). The first term allows the attitude and motors to respond. The second estimates travel while the 1 m/s² command slew removes speed. At 1 m/s this projects a 1 m stop. It limits commanded acceleration and tilt slew and freezes its integral correction when motor outputs saturate. Near ±38 m on either axis it tapers outward motion while allowing inward travel. Freshness, counter progression, range and position innovation are checked before accepting a fix. Two consecutive accepted fixes establish tracking. A lost fix slews the attitude request toward level while healthy pressure retains altitude. A recovered fix establishes a new local anchor. Pressure loss still coasts past 80 ms and cuts at 300 ms.

The simulator starts with the fuselage pointing east. The firmware propagates this **assumed initial heading** from the gyro. It continues updating attitude with fresh IMUs while disarmed and retains the quaternion when clearing PID history at rearm. The model uses ideal bias-corrected gyros and slow gravity correction during powered horizontal acceleration. Absolute yaw after a power cycle or unobserved rotation requires an external heading reference. The native `DH_POSITION_TRACE=1` diagnostic writes sequence, microseconds, flight/position-active flags, east/north anchor, east/north commanded speed, then body roll/pitch half-angle requests. Its six physical quantities are signed Q16. The native test independently turns the simulated gyro through 90° while disarmed and checks that forward commands on the second flight point north.

`check_position.py` also drives full outward and inward stick from ±36 m in a longitudinal rigid-body and motor model. A run starting at the origin checks that a full command can cross the distance where the boundary cases braked. For the recorded Xbox full-right incident, the following native replay verifies the wire-file digest, decodes the measured SPI and receiver traffic, and checks the 6 ms IMU-loss cutoff. A paired replay delivers the next 45 genuine transmitted IMU readings at 2 ms intervals under the same recorded stick input. It checks continued motor enable over that 90 ms window. Use the closed-loop Gazebo replay to evaluate the ensuing flight path.

```sh
python tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/check_assisted_capture.py --capture build/flight/F07/xbox-assisted01 --firmware build/flight/F07/position-app --output build/flight/F07/position-incident-check
```

## Reversible Gazebo conversion

```sh
python tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/build.py --vtol --native --output build/flight/F07/vtol-app
python tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/check_vtol.py --firmware build/flight/F07/vtol-app --output build/flight/F07/vtol-faults
python tools/env/run.py run -- python3 -B sw/flight/gazebo-hil/check_vtol_crsf.py --firmware build/flight/F07/vtol-app --output build/flight/F07/vtol-receiver
python tools/env/run.py run -- python3 -B dv/flight/gazebo/check_vtol_rtl.py --model build/flight/F01/unified-model-final --firmware build/flight/F07/vtol-app --output build/flight/F07/vtol-timing
python -u -B dv/flight/gazebo/check_assisted_sil.py --vtol --firmware build/flight/F07/vtol-app/rt-sil --history-samples 30 --radio-history-samples 16 --output build/flight/F07/vtol-gazebo
```

The `gazebo-realtime-vtol500` image accepts the same external BMI and receiver traffic as the assisted hover image. The absolute switch protocol uses CH6 = 1811 and requests wing flight with CH3 high or hover with CH3 low. The Xbox button protocol uses CH6 = 1760. Each new Y press changes CH3 once, and the MCU interprets that edge in its current mode. Arming requires CH3 low. A forward request requires settled flight at least 3 m above the simulated pad, healthy pressure and GNSS, and room to decelerate before the navigation boundary. After a declined press, either direction of the next edge can request conversion. A press late in a slow return can wait up to three seconds for hover to settle. A second press or lost input validity cancels that request.

Once the wing supports flight, left-stick X commands a coordinated bank. Pulling left-stick Y back commands nose-up pitch and pushing forward commands nose-down pitch. Centered pitch uses vertical-speed feedback to trim the airplane. On leaving established cruise the controller captures measured altitude for return. RT and LT command vertical speed in hover. B disarms throughout.

The host marks wider GNSS records with pressure tag `0x5a6`. They use 1 m position and 0.025 m/s velocity increments. The ordinary `0x5a5` fine format remains available near the pad. The observer integrates successive measured velocities and constrains position to the interval represented by each rounded wide coordinate. Fresh pressure, IMU and GNSS measurements enter through production peripherals. The firmware receives no wing load, true airspeed or simulated pose.

The 500 Hz estimator propagates the simulated bias-free gyro during conversion. Release of the rear motor requires sustained credible GNSS forward speed, recent pressure, and acceptable height, sink and attitude. The ground-speed check allows for an assumed 2 m/s tailwind. The published Gazebo panel and motor parameters determine the trim table. Loss of GNSS commands a bounded return toward lifting-rotor geometry, with pressure continuing to regulate height. Loss of IMU, pressure or RC retains the bench's shutdown deadlines. Validation observes actual simulated loads, hinge angles, flight path and the nine sampled PWM outputs. These assumptions and checks apply to this Gazebo plant.
