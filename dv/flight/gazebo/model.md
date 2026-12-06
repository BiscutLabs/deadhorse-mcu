# Unalaska 750 mm Tilt-Tail Tricopter VTOL Flying Wing Model

The Gazebo HIL plant models the **Unalaska 750 mm** tilt-tail tricopter VTOL flying wing (`unalaska.sdf`, `meshes/unalaska.obj`, `unalaska_forces.hh`, `stallion_system.cc`).

## Airframe & Mass Properties

- **3D skin mesh:** `meshes/unalaska.obj` (`8,002` vertices, `16,000` triangles, watertight closed 2-manifold QEM decimation), converted from the Unalaska extended-nose blended CAD skin into Gazebo FLU centered at CG (`x: [-0.286, +0.236] m`, `y: [-0.375, +0.375] m`, `750 mm` span).
- **Mass & inertia:** `1.37 kg` (`4S2P` configuration), `Ixx = 0.055`, `Iyy = 0.038`, `Izz = 0.085 kg·m²`.
- **Aerodynamic surfaces:** `0.212 m²` total blended wing + swept outer panels + outboard elevons (`x_np ≈ -0.024 m`, ~8.5% static margin), upright wingtips (`2 × 0.017 m²`), and rear ventral fin (`0.0066 m²`).

## Propulsion & Zero Tilt-Vectoring Policy

- **Front lift motors (2, fixed upward `+Z`):** Mounted on the nose cross-tube at `(+0.136, ±0.250, +0.025) m`, `12 N` max each (`35.2%` hover weight share each). Strictly **OFF (`1000 µs`)** in fixed-wing flight.
- **Rear tail motor (1, 2-axis pivoting, bidirectional 3D ESC):** Mounted at `(-0.324, 0, 0) m` aligned with the vertical CG thrust line, `±16 N` max (`29.6%` hover weight share). Uses a bidirectional ESC (`1500 µs` = stopped, `1500..2000 µs` = forward hover spin pulling `+Z`, `1500..1000 µs` = reversed pusher spin pushing `+X`). Swivels backward & down (`-Y` axis) from `0°` (`+Z`, `1000 µs`) in hover to `90°` (`-X` behind tail, `2000 µs`) in fixed-wing, stopping briefly during the swivel and reversing spin direction in pusher mode, with `±15°` lateral yaw swivel (`servo[1]`) in hover.
- **Zero tilt-vectoring in fixed-wing:** Once fixed-wing flight latches (`u_body >= 13.5 m/s`), the front lift motors stay strictly `1000 µs` (OFF), `tail_tilt` (`servo[0]`) stays strictly locked at `2000 µs` (`90°` backward), `tail_yaw` (`servo[1]`) stays strictly locked at `1500 µs` (`0°`), rear motor runs strictly reversed (`1000..1500 µs`), and 100% of pitch and roll control comes from the outboard elevons (`servo[2]`, `servo[3]`).
