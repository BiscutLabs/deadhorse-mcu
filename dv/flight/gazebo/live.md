# Live Gazebo plant

The native Gazebo Harmonic server advances the Stallion model in 2 ms DART steps.
The aircraft starts level on three passive test feet with zero rotor thrust.
The feet have contact geometry only. Mass, inertia, rotors, actuator response and
aerodynamics come from the [common plant](model.md). The SDF for the ordinary
1 ms stepped hover campaign remains the source of the airframe. A live session
writes its derived SDF into its own build directory.

Run the host-only transport and dynamics check with a visible follow camera.
Use a fresh output path for each run. Add `--headless` to omit the window.

```powershell
python dv/flight/gazebo/check_live_plant.py --output build/flight/F07/live-plant-test --seconds 60
```

The check sends nine synthetic PWM widths from Windows. It records original
host send times, received activation IDs, every native sensor/physics record
and a Gazebo screenshot. It measures roll at rest, servo movement, lift-off,
stop-on-transport-loss and restart with disabled outputs. It sends duplicate,
stale, future-dated and foreign-port records directly to exercise the Linux
receiver. The 250 Hz synthetic PWM cadence and mean 500 Hz simulation cadence
have an assumed ±2% diagnostic window. See the receipt for actual sampling
intervals, missed records and delay tails. This check exercises the host only.
Board data and firmware timing come from the hardware runner.

## Integrating a physical capture

Use `LivePlant(output_path, gui=True)` from `live_plant.py` as a context
manager. Enter builds the Gazebo plug-in, creates one Docker Desktop localhost
UDP mapping, opens the native server and optionally follows the aircraft. It
returns when an actual native IMU sample and the body/joint state have the
same simulation timestamp, the support height is within 3 mm of 0.100 m and
the vertical gravity and gyro checks are within their startup windows.
`recv(timeout=.1)` returns the next timestamped observation. Use one dedicated
receiver thread. The first call returns the checked startup sample. A separate
producer thread may call `pwm(seq, widths)` whenever it captures another
complete actuator frame. Both methods use OS timers and sockets.

Supply an extended monotonic frame ID starting at one. The bridge should
extend wrapping FPGA counters and handle resets explicitly. Active integer
widths range from 900 to 2100 µs for all nine channels in front-left motor,
front-right motor, rear motor, left and right tilt, left and right aileron,
then left and right V-tail order. Supply nine zeroes for output disable.
Capture the actual enables and partial edges in the external hardware log.
When no new complete frame arrives, send nothing. A repeated or delayed
record cannot extend the plant's freshness window.

## Local UDP wire format

All fields use little-endian layout with no padding. The pinned Linux amd64
image and Python decoder use IEEE-754 binary32 for state scalars. The UDP
socket is published only on 127.0.0.1 under a Docker-assigned port. The plant
accepts one random 64-bit session ID from its generated SDF and binds the
first matching hello to its UDP source address/port for the life of the world.

| Packet | Python struct | Contents, in order |
| --- | --- | --- |
| Hello or PWM, 54 bytes | `<4s4Q9H` | Four-byte tag `SLH1` or `SLP1`, session, external PWM frame ID, host send time in ns (QPC on Windows), echoed source-wall ns from the most recently received sensor record, nine PWM widths |
| Wall pacing, 54 bytes | `<4s4Q9H` | `SLC1`, session, increasing physical STATUS request ID, host send time, echoed source-wall time, rate correction in ppm plus 2000, eight zero words |
| State, 222 bytes | `<4s10Q3I9H27f` | `SLS1`, session, native sequence, simulation ns, planned release ns, post-physics ns, sample send ns, latest accepted frame ID, applied frame ID, native receive ns of latest command, echoed host send ns, flags, cumulative rejected records, cumulative superseded records, nine applied pulse widths, 27 floats as below |

All numeric hello fields following session are zero. PWM IDs must strictly
increase. A malformed, duplicate, wrong-source or stale reference cannot
update an actuator. On each step the plant accepts the latest valid pending
frame. Each valid frame displaced within that same step increments the
superseded counter. If the latest valid frame is at least 100 ms old on the
native clock, the model requests zero thrust, vertical tilt and neutral
surfaces. Existing physical response lags still apply. The reported widths and
applied ID become zero. It retains the last received ID and receive time for
the trace. Bit 0 records active outputs and bit 1 records a stale link. An
explicit disable frame has a real applied ID, zero widths and bit 0 clear.
An explicit Gazebo world reset returns the model to its supported posture,
starts a new simulation-time epoch, clears pending IMU/state pairs and
disables thrust. Frame IDs still increase across this reset. The native
receiver rejects references dated before reset. A host campaign that requires
one continuous simulation timeline should end its capture on a rewind.

The 27 floats carry native IMU specific force (3, body FLU, m/s²),
gyroscope (3, body FLU, rad/s), body position (3, world ENU, m),
body-to-world quaternion (w, x, y, z), linear and angular velocities (3 each,
world ENU, m/s and rad/s), the six observed hinge coordinates (rad), wing
force along world +Z (N) and air-relative speed (m/s). Positive forward
rotor tilt increases both hinge coordinates. Downward trailing-edge motion
gives negative surface hinge coordinates. Settled level specific force
reads +9.80665 m/s² on body Z. Use the same BMI270 counts conversion as the
stepped runner. Use `gyro` for body angular rates, including when the aircraft
is banked. The quaternion describes FLU relative to ENU.

The native session joins Gazebo's IMU publication and post-physics observation
on their exact simulation timestamp. Each live record has `sim_ns = seq *
2,000,000`. Gaps expose missing physics/IMU pairs or dropped host datagrams.
The release, post-physics, send and command-receive fields use Linux
`CLOCK_MONOTONIC_RAW`. The host stores its own receive and send QPC timestamps.
Use differences within a clock domain, e.g. host receipt minus echoed host
command send, or native packet send minus native release. The working thread
sleeps until an absolute raw-clock deadline every physics step. Native
per-step logging and SQLite scene recording are off during live operation.
The independent recorded observations retain the state needed for later
analysis. A mean real-time factor around one does not establish individual
firmware deadlines or bounded USB latency.

The physical runner queues ten genuine samples before GO. That is 20 ms of
simulation history and leaves six empty slots in the fixture. For transport
stress, `--fifo-target 14` queues 28 ms of history and leaves two slots. The initial depth
comes from the fixed prefill. Subsequent depths come from periodic hardware STATUS
responses every 0.5 s. A three-observation median targets the selected depth. An error beyond
half a sample requests 1000 ppm per excess sample, clamped to ±2000 ppm and slewed
by at most 250 ppm per observation. At target the controller retains at most
100 ppm of its previous trim for small oscillator differences. A faster source
refills the queue. The simulator returns to nominal pacing two seconds after the
last accepted correction and keeps separate replay protection for pace and PWM.

The measured 28 ms physical run with isolated simulator and GUI cores had zero
missed fixture releases, but the scripted negative roll window still measured
+0.00418 rad/s. This longer sensor history failed the roll reversal check.
Use the 10-slot flight operating point for handling. [Physical 28 ms capture](../../../build/flight/F07/live-clock02/result.json)

Each running STATUS row records its requested `wall_faster_ppm`. Consecutive
native `deadline_ns` fields measure the actual wall period, with a nominal
2,000,000 ns minus 2 ns per positive ppm. Every consecutive `sim_ns` advances
exactly 2,000,000 ns. The strict fixture release, sequence, overflow and latency
checks continue to apply to the hardware run. Run
`python dv/flight/gazebo/test_fifo_pacing.py` for the accelerated synthetic
oscillator, jitter, recovery and undisciplined-clock negative controls.

## Native flight-controller handling regression

The native RT500 build runs the same estimator, control and receiver parsing
code as the bench application. Supply the passing native build receipt and a
fresh output directory. Add `--gui` to watch the run.

```powershell
python dv/flight/gazebo/check_pilot_sil.py --sil-receipt build/flight/F07/rt-yaw-sil01/result.json --output build/flight/F07/my-pilot-sil
```

The driver verifies the native binary digest, collects ten genuine 2 ms
Gazebo IMU observations, then presents the oldest sample to each control
tick with 20 ms of sensor history. Use `--history-samples 14` for the 28 ms
transport stress profile. It supplies the
scripted pilot's actual CRSF bytes every 20 ms until the radio-loss interval.
Every second tick it sends the native controller's nine calculated pulse
widths to the plant. The trace contains each input, its source timestamp,
the native output and the actual motion and joints Gazebo reported after
applying that output. This invokes the firmware's native input interface.
Production UART, SPI, DMA, PWM pin timing and hardware deadlines are checked
by the separate FPGA campaign.

The native handling regression runs the checked controller as a local process
inside the pinned Gazebo guest. Its 500 Hz control loop uses guest loopback.
The Windows host timestamps two flushed markers from the guest at the first
and last control observations; `host-clock.json` records that independent
elapsed time. The physical FPGA campaign continues to stream every sensor
sample and PWM report across its Windows links.

Both handling audits project Gazebo's world angular velocity onto body axes
using the observed quaternion. They score the median body rate from 40 to
350 ms after each stick reversal, with the required sign and magnitude above
0.003 rad/s. The test also checks arming, lift-off, loss of radio and disabled
outputs when the radio returns with the arm switch high. A handling failure
returns a nonzero status and retains its evidence.
