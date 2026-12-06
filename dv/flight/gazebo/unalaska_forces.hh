// Unalaska 750 mm tilt-tail tricopter VTOL flying wing, SI units (FLU body frame).
// Two fixed upward front lift motors + one 2-axis pivoting rear tail motor + two elevons.
#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <gz/math/Vector3.hh>

namespace stallion {
using Vec = gz::math::Vector3d;
using Pulses = std::array<double, 9>;
constexpr double Pi = 3.14159265358979323846;
constexpr double Gravity = 9.80665;

struct Wrench {
    Vec force, torque;
    void at(const Vec &position, const Vec &f) {
        force += f;
        torque += position.Cross(f);
    }
};

// A lifting panel with spanwise flow removed. Positive deflection lowers its trailing edge.
inline void panel(Wrench &w, const Vec &r, const Vec &normal, double area,
                  double deflection, const Vec &v, const Vec &omega) {
    const Vec local = v + omega.Cross(r);
    const double u = local.X(), vn = local.Dot(normal);
    const double speed = std::hypot(u, vn);
    if (speed < 1e-8) return;
    const double qS = 0.5 * 1.225 * speed * speed * area;
    const double alpha = std::atan2(-vn, u);
    const double cl = u > 0 ? std::clamp(4.2 * (alpha + 0.50 * deflection), -1.1, 1.1) : 0;
    const double cd = 0.035 + 0.09 * cl * cl + 0.9 * std::pow(std::sin(alpha), 2);
    const Vec chord(1, 0, 0);
    w.at(r, qS / speed * (cl * (normal * u - chord * vn) - cd * (chord * u + normal * vn)));
}

namespace unalaska {

constexpr double Mass = 1.37;
constexpr double FrontMaxThrust = 12.0;
constexpr double RearMaxThrust = 16.0;
// Moment balance about CG: x_front = +0.136 m, x_rear = -0.324 m -> 35.2% / 35.2% / 29.6%.
constexpr double FrontTrim = Mass * Gravity * (0.324 / (2.0 * 0.460));
constexpr double RearTrim = Mass * Gravity * (0.136 / 0.460);
// Bidirectional rear ESC: 1500 us = stopped, 1500..2000 us = forward hover lift (+Z),
// 1500..1000 us = reversed pusher thrust (+X when swiveled 90 deg backward).
constexpr Pulses Trim{
    1000 + 1000 * FrontTrim / FrontMaxThrust,
    1000 + 1000 * FrontTrim / FrontMaxThrust,
    1500 + 500 * RearTrim / RearMaxThrust,
    1000, 1500, 1500, 1500, 1500, 1500};
constexpr Pulses Parked{1000, 1000, 1500, 1000, 1500, 1500, 1500, 1500, 1500};

struct Actuators {
    std::array<double, 3> thrust{FrontTrim, FrontTrim, RearTrim};
    // [0]=tail_tilt (0..pi/2 backward), [1]=tail_yaw (-15..+15 deg), [2]=elevon_l, [3]=elevon_r, [4..5]=unused
    std::array<double, 6> angle{};

    void advance(const Pulses &us, double dt, int /*jammedTilt*/ = 0) {
        const double fraction = -std::expm1(-dt / 0.035);
        for (size_t i = 0; i < 2; ++i) {
            double target = FrontMaxThrust * std::clamp((us[i] - 1000.0) / 1000.0, 0.0, 1.0);
            thrust[i] += fraction * (target - thrust[i]);
        }
        double rearTarget = RearMaxThrust * std::clamp((us[2] - 1500.0) / 500.0, -1.0, 1.0);
        thrust[2] += fraction * (rearTarget - thrust[2]);
        std::array<double, 6> target{};
        target[0] = (Pi / 2.0) * std::clamp((us[3] - 1000.0) / 1000.0, 0.0, 1.0);
        target[1] = (15.0 * Pi / 180.0) * std::clamp((us[4] - 1500.0) / 450.0, -1.0, 1.0);
        target[2] = (25.0 * Pi / 180.0) * std::clamp((us[5] - 1500.0) / 450.0, -1.0, 1.0);
        target[3] = (25.0 * Pi / 180.0) * std::clamp((us[6] - 1500.0) / 450.0, -1.0, 1.0);
        const std::array<double, 6> rates{6.0, 5.0, 6.0, 6.0, 5.0, 5.0};
        for (size_t i = 0; i < 6; ++i) {
            const double step = dt * rates[i];
            angle[i] += std::clamp(target[i] - angle[i], -step, step);
        }
    }
};

inline Wrench loads(const Actuators &a, const Vec &airspeed, const Vec &omega,
                    Vec *wingLoad = nullptr) {
    Wrench w;
    // Two fixed upward front lift motors at nose cross-tube (x=+0.136, y=+-0.250, z=+0.025).
    const std::array<Vec, 2> frontHubs = {Vec(0.136, 0.250, 0.025), Vec(0.136, -0.250, 0.025)};
    const Vec up(0, 0, 1);
    for (size_t i = 0; i < 2; ++i) {
        const Vec v = airspeed + omega.Cross(frontHubs[i]);
        w.at(frontHubs[i], a.thrust[i] * (up - 0.015 * (v - up * up.Dot(v))));
    }
    // One 2-axis pivoting rear tail motor at (-0.324, 0, 0.0) aligned with vertical CG thrust line.
    // angle[0] = backward pitch tilt about -Y (0=UP hover +Z, pi/2=BACKWARD -X pusher);
    // angle[1] = lateral yaw swivel about +X.
    // Exact kinematic axis: R_y(-angle[0]) * R_x(angle[1]) * (0,0,1) = (-st*cp, -sp, ct*cp).
    // Forward spin (thrust[2] > 0) pulls +Z in hover; reversed spin (thrust[2] < 0) pushes +X at 90 deg!
    const Vec tailHub(-0.324, 0.0, 0.0);
    const double st = std::sin(a.angle[0]), ct = std::cos(a.angle[0]);
    const double sp = std::sin(a.angle[1]), cp = std::cos(a.angle[1]);
    const Vec tailAxis(-st * cp, -sp, ct * cp);
    const Vec vt = airspeed + omega.Cross(tailHub);
    w.at(tailHub, a.thrust[2] * tailAxis - 0.015 * std::abs(a.thrust[2]) * (vt - tailAxis * tailAxis.Dot(vt)));

    // Center blended body wing (area = 0.084 m^2, forward of CG with extended nose).
    // Combined with swept outer panels (2 x 0.048 m^2) and outboard elevons (2 x 0.016 m^2),
    // total area = 0.212 m^2 with neutral point at x = -0.024 m (~8.5% static margin).
    Wrench wing;
    panel(wing, Vec(0.008, 0.0, 0.0), Vec(0, 0, 1), 0.084, 0.0, airspeed, omega);
    for (size_t i = 0; i < 2; ++i) {
        const int side = i == 0 ? 1 : -1;
        panel(wing, Vec(-0.020, side * 0.210, 0.0), Vec(0, 0, 1), 0.048, 0.0, airspeed, omega);
        // Elevon hinge line at x=-0.120 m, y=+-0.200 m; positive deflection = trailing edge down.
        // Flap camber factor (2.2) models the 25%-chord elevon modifying lift over the swept section.
        panel(wing, Vec(-0.120, side * 0.200, 0.0), Vec(0, 0, 1), 0.016, 2.2 * a.angle[2 + i], airspeed, omega);
    }
    w.force += wing.force;
    w.torque += wing.torque;
    if (wingLoad) *wingLoad += wing.force;

    // Upright wingtips (2 x 0.017 m^2) and rear ventral fin (0.0066 m^2) for directional stability.
    panel(w, Vec(-0.155,  0.375,  0.055), Vec(0, 1, 0), 0.017, 0.0, airspeed, omega);
    panel(w, Vec(-0.155, -0.375,  0.055), Vec(0, 1, 0), 0.017, 0.0, airspeed, omega);
    panel(w, Vec(-0.200,  0.000, -0.055), Vec(0, 1, 0), 0.0066, 0.0, airspeed, omega);

    // Compact blended-body parasitic drag.
    for (size_t i = 0; i < 3; ++i) {
        constexpr std::array<double, 3> dragArea{0.007, 0.030, 0.045};
        w.force[i] -= 0.5 * 1.225 * dragArea[i] * std::abs(airspeed[i]) * airspeed[i];
    }
    return w;
}

}  // namespace unalaska
}  // namespace stallion
