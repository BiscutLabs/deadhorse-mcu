"""Independent pilot handling oracle using post-physics angular velocity."""
import math
import statistics

AXES = ("roll+", "roll-", "pitch+", "pitch-", "yaw+", "yaw-")


def body_rates(quaternion, world):
    """Rotate an ENU vector by the inverse of the FLU-to-ENU orientation."""
    w, x, y, z = quaternion
    if not math.isclose(sum(v*v for v in quaternion), 1., abs_tol=1e-5):
        raise ValueError("non-unit Gazebo attitude quaternion")
    # Columns of the body-to-world rotation matrix are body unit axes in ENU.
    axes = ((1-2*(y*y+z*z), 2*(x*y+w*z), 2*(x*z-w*y)),
            (2*(x*y-w*z), 1-2*(x*x+z*z), 2*(y*z+w*x)),
            (2*(x*z+w*y), 2*(y*z-w*x), 1-2*(x*x+y*y)))
    return tuple(sum(a*v for a,v in zip(axis, world)) for axis in axes)


class PilotMotion:
    def __init__(self):
        self.body = {name: [] for name in AXES}
        self.world = {name: [] for name in AXES}

    def observe(self, t, state):
        for i, name in enumerate(AXES):
            start = 3 + i*.5
            if start+.04 < t < start+.35:
                world = state["angular_velocity"]
                body = body_rates(state["quaternion_wxyz"], world)
                self.body[name].append(body[i//2])
                self.world[name].append(world[i//2])
                break

    @staticmethod
    def medians(values):
        return {name: statistics.median(samples) if samples else None for name,samples in values.items()}

    def directions(self):
        return {name: value is not None and (value if name.endswith("+") else -value) > .003
                for name,value in self.medians(self.body).items()}
