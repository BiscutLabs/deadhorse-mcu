# Stallion Gazebo plant

The original meshes and panel layout show a two-tilting-front, fixed-rear tricopter with a wing and split V-tail. The plant takes nine measured PWM widths and applies forces to a free six-degree-of-freedom body. Gazebo integrates rigid-body motion and produces IMU and odometry samples. The plant contains no flight controller.

## Units and model provenance

All local geometry uses metres and forward–left–up body axes. World Z is up. Sensor position and body origin coincide near the center of mass. A positive roll raises the left side. The accelerometer reports specific force in m/s², including approximately +9.80665 on Z at level hover. Angular velocity uses rad/s. The sensor model for these checks is ideal. The bench adapter performs BMI270 quantization. Odometry is independent world truth for the checker.

| Input | Value and basis |
| --- | --- |
| Overall span and length | 1.34 m and 0.99 m, manufacturer specification, used to bound the original 3D art. [Flightory dimensional data](https://flightory.com/product/stallion-vtol/) |
| Mass | Assumed 2.50 kg, midpoint of the manufacturer's published 2–3 kg range. The main link is 2.494 kg and six hinged links are 0.001 kg each. The center of mass is on the centerline. |
| Inertia | Assumed main-link principal moments (0.22, 0.15, 0.32) kg·m². Gazebo also accounts for the moving links. |
| Rotor application points | Assumed FL, FR and rear centers at (0.12, ±0.34, 0.05) m and (−0.30, 0, 0.05) m. Front thrust tilts about body Y. |
| Thrust model | Assumed 0–25 N linear in input over 1000–2000 µs per rotor, with a first-order 40 ms thrust response. Disk in-plane drag coefficient 0.015 s/m. Shaft reaction torque and inflow interactions are omitted. |
| Actuator dynamics | Assumed front tilt rate limit 2 rad/s, travel 0–π/2. Left tilts forward with increasing pulse and right with decreasing pulse. Four surfaces have ±25° travel over 1500 ±450 µs and 5 rad/s rate limit. Increasing pulse lowers the trailing edge on its own panel. The modeled position servo holds the hinge during each integration step with an assumed effort limit of 1 N·m. |
| Wing and V-tail | Two 0.12 m² wing half-panels, two 0.021 m² tail panels inclined 35°. Assumed lift slope 4.2/rad, control effectiveness 0.50, lift coefficient limited to ±1.1 and induced drag coefficient 0.09. Body drag areas (0.012, 0.045, 0.060) m². Constant air density 1.225 kg/m³. |
| Trim | Calculated independently from weight and rotor lever arms. Each front rotor supplies 5/14 of the weight and the rear supplies 2/7. Neutral pulses are approximately 1350.24, 1350.24, 1280.19, 1000, 2000, 1500, 1500, 1500, 1500 µs. |

The world starts 3 m above the pad, level and stationary, with rotors already spinning at calculated hover trim. The trim state is an explicit scenario initial condition. Subsequent forces follow the applied pulses. Rotor blade visuals show disk orientation; the blade shapes do not animate shaft RPM. Input validity (nine finite widths between 900 and 2100 µs) is separate from physical travel and force saturation.

## Gazebo services and observations

| Name | Type and behavior |
| --- | --- |
| `/stallion/pwm` | `gz.msgs.Double_V` request and `gz.msgs.Boolean` response. Atomically stage nine widths in µs, ordered FL motor, FR motor, rear motor, L/R tilt, L/R aileron, L/R ruddervator. A false response leaves the previous state intact. The service acknowledges staging. Step the paused world to apply the command. |
| `/stallion/roll_impulse` | `gz.msgs.Double` → `gz.msgs.Boolean`. Apply one signed body-X impulse in N·m·s during the next physics step. A second pending impulse is rejected. |
| `/stallion/wind` | `gz.msgs.Vector3d` → `gz.msgs.Boolean`. Uniform world-frame wind velocity in m/s, held until changed. |
| `/stallion/jam_tilt` | `gz.msgs.Int32` → `gz.msgs.Boolean`. Set 0 to release, 1 to freeze the current left hinge angle, or 2 to freeze the right. Sensor and PWM transport continue. |
| `/stallion/imu` | Native `gz.msgs.IMU` with simulation timestamp, ideal body-frame angular rate and specific force, configured at 1 kHz. |
| `/stallion/odometry` | `gz.msgs.Odometry` with simulation timestamp, position and attitude in the world, configured at 1 kHz. |
| `/stallion/loads` | `gz.msgs.Float_V`, simulation timestamp. Values in order are left and right hinge positions read from the Gazebo solver in radians, the applied wing-panel force resolved in world Z in newtons, and the air-relative speed at the body in m/s. Published at every physical step with subscribers. |
| `/stallion/pressure` | Native `gz.msgs.FluidPressure`. Ideal atmospheric pressure in pascals at 50 Hz. |
| `/stallion/mag` | Native `gz.msgs.Magnetometer`. Body-frame field in teslas at 100 Hz. The Harmonic plugin explicitly selects teslas and an ENU Earth frame. |
| `/stallion/gnss` | Native `gz.msgs.NavSat`. WGS84 latitude, longitude, altitude and ENU velocity at 10 Hz. The assumed origin is 0° N, 0° E at sea level. |

The present MCU bench consumes the IMU through the BMI270 SPI peer. Pressure, magnetic field and GNSS are independent simulator streams available for future MS5611, IST8310 and M10 peripheral peers.

The nominal step is 1 ms. Airspeed at each lifting element includes body rotation and the requested wind. The lifting panels account for local incidence, control deflection, lift and drag. The rear rotor stays vertical throughout tilt. The model uses simplified bounded coefficients at high incidence. Transition and stall predictions remain unvalidated.

## Model checks

From the repository root **inside the pinned Gazebo environment**, use a fresh evidence directory.

```sh
cmake -S dv/flight/gazebo -B build/flight/gazebo/plugin -DCMAKE_BUILD_TYPE=Release
cmake --build build/flight/gazebo/plugin -j4
python3 dv/flight/gazebo/check_model.py --plugin-build build/flight/gazebo/plugin --output build/flight/F02/model-01
```

Analytical checks use weight balance, lever arms and channel signs. They exercise swapped front motors and an inverted left V-tail signal. The real Gazebo world checks use measured IMU and odometry, positive and negative roll disturbances, single motor steps, tail responses under headwind, tilting forward and back, and commanded symmetric tilt with a mechanically jammed right hinge. The timestep refinement check uses 1 ms and 0.5 ms integrations over the same 120 ms response. Prototype comparison tolerances of 0.0004 rad and 0.004 rad/s correspond to one nominal step at 0.4 rad/s and 4 rad/s².

No Stallion rig or flight measurements were supplied for fitting or hold-out validation. To calibrate, measure mass and CG, measure principal inertias, sweep each rotor on a thrust stand, measure both tilt servos including their lag, and identify wing/tail aerodynamics separately. Reserve independent maneuver or rig traces for validation before using the model to infer the aircraft's flight envelope. Simulated rejection of a disturbance validates the prototype signal chain under these assumptions.

## Watching a transition

Run the visual episode from the repository root with Docker and the Gazebo display available.

```sh
python dv/flight/gazebo/run.py run --target plant --scenario transition --output build/flight/F02/transition-01
python dv/flight/gazebo/run.py replay build/flight/F02/transition-01 --output build/flight/F02/transition-replay-01
```

An external scripted pilot uses simulator truth to hold approximately 3 m altitude, accelerate, transfer vertical force to the wing and brake back to a hover farther along the flight path. It sends all nine pulses through the public PWM service every 10 ms. The solver integrates in 1 ms steps. The host owns this demonstration. Separate hover runs on the RTL or FPGA target source pulses from the MCU.

| Scheduled simulation time | Pilot segment and evidence |
| --- | --- |
| 0–1 s | Initial stationary hover with near-vertical front rotors. |
| 1–8 s | Advance the front rotors and accelerate toward 18 m/s. |
| 8–11 s | Require airspeed above 15 m/s, both observed hinges past 70° and upward wing-panel force exceeding 75% of model weight for the entire interval. |
| 11–21 s | Reduce speed and bring the front rotors back toward vertical. |
| 21–24 s | For the last full second, require speed below 0.5 m/s, both observed hinges within 5° of vertical and height within 0.2 m of the initial hover. |

The full maneuver must remain between 2 and 4 m. The synchronized trace holds observed airspeed, both hinge positions, wing vertical load, pose, IMU samples and every applied pulse. The result file gives segment boundaries and terminal measurements. The visualizer records Gazebo state for interactive replay.
