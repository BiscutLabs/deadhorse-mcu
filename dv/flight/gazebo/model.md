# Unalaska 750 mm Tilt-Tail Tricopter VTOL Flying Wing Model

The Gazebo HIL plant models the **Unalaska 750 mm** tilt-tail tricopter VTOL flying wing (`unalaska.sdf`, `meshes/unalaska.obj`, `unalaska_forces.hh`, `stallion_system.cc`).

## Airframe & Mass Properties

- **3D skin mesh:** `meshes/unalaska.obj` (`6,793` vertices, `13,939` triangles), converted from the Unalaska extended-nose blended CAD skin into Gazebo FLU centered at CG (`x: [-0.286, +0.236] m`, `y: [-0.375, +0.375] m`, `750 mm` span).
- **Mass & inertia:** `1.37 kg` (`4S2P` configuration), `Ixx = 0.055`, `Iyy = 0.038`, `Izz = 0.085 kg·m²`.
- **Aerodynamic surfaces:** `0.212 m²` total blended wing + swept outer panels + outboard elevons (`x_np ≈ -0.024 m`, ~8.5% static margin), upright wingtips (`2 × 0.017 m²`), and rear ventral fin (`0.0066 m²`).

## Propulsion & Zero Tilt-Vectoring Policy

- **Front lift motors (2, fixed upward `+Z`):** Mounted on the nose cross-tube at `(+0.136, ±0.250, +0.025) m`, `12 N` max each (`35.2%` hover weight share each). Strictly **OFF (`1000 µs`)** in fixed-wing flight.
- **Rear tail motor (1, 2-axis pivoting):** Mounted at `(-0.324, 0, 0) m` aligned with the vertical CG thrust line, `16 N` max (`29.6%` hover weight share). Pivots `0°` (`+Z`, `1000 µs`) in hover to `90°` (`+X` pusher, `2000 µs`) in fixed-wing, with `±15°` lateral yaw swivel (`servo[1]`) in hover.
- **Zero tilt-vectoring in fixed-wing:** Once fixed-wing flight latches (`u_body >= 13.5 m/s`), the front lift motors stay strictly `1000 µs` (OFF), `tail_tilt` (`servo[0]`) stays strictly locked at `2000 µs` (`90°`), `tail_yaw` (`servo[1]`) stays strictly locked at `1500 µs` (`0°`), and 100% of pitch and roll control comes from the outboard elevons (`servo[2]`, `servo[3]`).
