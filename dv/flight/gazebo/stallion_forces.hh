// Indicative bench airframe, SI units. See model.md before interpreting results.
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
constexpr double Mass = 2.50;
constexpr double MaxThrust = 25.0;
// Moment equilibrium about CG: 2 * 0.12 * F_front = 0.30 * F_rear.
constexpr double FrontTrim = Mass * Gravity * 5.0 / 14.0;
constexpr double RearTrim = Mass * Gravity * 2.0 / 7.0;
constexpr Pulses Trim{
    1000 + 1000 * FrontTrim / MaxThrust, 1000 + 1000 * FrontTrim / MaxThrust,
    1000 + 1000 * RearTrim / MaxThrust, 1000, 2000, 1500, 1500, 1500, 1500};

struct Wrench {
    Vec force, torque;
    void at(const Vec &position, const Vec &f) {
        force += f;
        torque += position.Cross(f);
    }
};

struct Actuators {
    std::array<double, 3> thrust{FrontTrim, FrontTrim, RearTrim};
    std::array<double, 6> angle{};  // L/R tilt, L/R aileron, L/R ruddervator

    void advance(const Pulses &us, double dt, int jammedTilt = 0) {
        double fraction = -std::expm1(-dt / 0.040);
        for (size_t i = 0; i < thrust.size(); ++i) {
            double target = MaxThrust * std::clamp((us[i] - 1000) / 1000, 0.0, 1.0);
            thrust[i] += fraction * (target - thrust[i]);
        }
        std::array<double, 6> target;
        target[0] = Pi/2 * std::clamp((us[3] - 1000)/1000, 0.0, 1.0);
        target[1] = Pi/2 * std::clamp((2000 - us[4])/1000, 0.0, 1.0);
        for (size_t i = 2; i < target.size(); ++i)
            target[i] = (25*Pi/180) * std::clamp((us[i+3] - 1500)/450, -1.0, 1.0);
        for (size_t i = 0; i < angle.size(); ++i) {
            if (static_cast<int>(i)+1 == jammedTilt) continue;
            const double travel = dt * (i < 2 ? 2.0 : 5.0);
            angle[i] += std::clamp(target[i] - angle[i], -travel, travel);
        }
    }
};

// A lifting panel with spanwise flow removed. Positive deflection lowers its
// trailing edge. The limited lift curve is intentionally unqualified at stall.
inline void panel(Wrench &w, const Vec &r, const Vec &normal, double area,
                  double deflection, const Vec &v, const Vec &omega) {
    const Vec local = v + omega.Cross(r);
    const double u = local.X(), vn = local.Dot(normal);
    const double speed = std::hypot(u, vn);
    if (speed < 1e-8) return;
    const double qS = 0.5 * 1.225 * speed * speed * area;
    const double alpha = std::atan2(-vn, u);
    const double cl = u > 0 ? std::clamp(4.2 * (alpha + 0.50 * deflection), -1.1, 1.1) : 0;
    const double cd = 0.035 + 0.09*cl*cl + 0.9*std::pow(std::sin(alpha), 2);
    const Vec chord(1, 0, 0);
    w.at(r, qS / speed * (cl * (normal*u - chord*vn) - cd * (chord*u + normal*vn)));
}

inline Wrench loads(const Actuators &a, const Vec &airspeed, const Vec &omega,
                    Vec *wingLoad = nullptr) {
    static const std::array<Vec,3> hubs = {Vec(.12,.34,.05), Vec(.12,-.34,.05), Vec(-.30,0,.05)};
    Wrench w;
    for (size_t i = 0; i < hubs.size(); ++i) {
        const double tilt = i < 2 ? a.angle[i] : 0;
        const Vec axis(std::sin(tilt), 0, std::cos(tilt));
        const Vec v = airspeed + omega.Cross(hubs[i]);
        // Small in-plane rotor drag proportional to thrust.
        w.at(hubs[i], a.thrust[i] * (axis - .015*(v - axis*axis.Dot(v))));
    }
    const double s = std::sin(35*Pi/180), c = std::cos(35*Pi/180);
    for (size_t i = 0; i < 2; ++i) {
        const int side = i == 0 ? 1 : -1;
        Wrench wing;
        panel(wing, Vec(-.04,side*.36,0), Vec(0,0,1), .12, a.angle[2+i], airspeed, omega);
        w.force += wing.force;
        w.torque += wing.torque;
        if (wingLoad) *wingLoad += wing.force;
        panel(w, Vec(-.42,side*.10,.08), Vec(0,-side*s,c), .021, a.angle[4+i], airspeed, omega);
    }
    // Parasitic body drag, including sideways and vertical motion.
    for (size_t i = 0; i < 3; ++i) {
        constexpr std::array<double,3> dragArea{.012,.045,.060};
        w.force[i] -= .5*1.225*dragArea[i]*std::abs(airspeed[i])*airspeed[i];
    }
    return w;
}
} // namespace stallion
