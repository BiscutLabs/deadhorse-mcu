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

The [proposed hover and altitude-hold design](hover-hold-design.md) describes the next sensor and control increment. This manual receiver image maps pilot trigger input directly to collective thrust.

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
