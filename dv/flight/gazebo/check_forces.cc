// The checks use symmetry, weight balance, lever arms and signs, independent
// of controller gains, firmware and the ECU's notion of channel direction.
#include "stallion_forces.hh"
#include <iostream>
#include <stdexcept>
using namespace stallion;

static void check(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

int main() {
    const Vec zero;
    const Actuators trim;
    auto neutral = loads(trim, zero, zero);
    check((neutral.force - Vec(0,0,Mass*Gravity)).Length() < 1e-9, "weight balance");
    check(neutral.torque.Length() < 1e-9, "trim moment");
    Actuators left = trim, right = trim;
    left.thrust[0] += 1;
    right.thrust[1] += 1;
    auto lw = loads(left,zero,zero), rw = loads(right,zero,zero);
    check(lw.torque.X() > 0 && rw.torque.X() < 0, "motor side assignment");
    check(std::abs(lw.torque.X() + rw.torque.X()) < 1e-9, "mirror roll");
    check(lw.torque.Y() < 0 && rw.torque.Y() < 0, "front motor pitch");
    left = trim;
    left.angle[0] = Pi/2;
    check(loads(left,zero,zero).force.X() > 0 && loads(left,zero,zero).torque.Z() < 0,
          "forward tilt left must yaw right");
    const Vec forward(12,0,0);
    for (size_t i = 0; i < 2; ++i) {
        auto a = trim;
        a.angle[2+i] = .1;
        auto delta = loads(a,forward,zero).torque - loads(trim,forward,zero).torque;
        check((i == 0 ? 1 : -1)*delta.X() > 0, "aileron sign");
        a = trim;
        a.angle[4+i] = .1;
        delta = loads(a,forward,zero).torque - loads(trim,forward,zero).torque;
        check(delta.Y() > 0 && (i == 0 ? 1 : -1)*delta.Z() > 0, "V-tail sign");
    }
    auto coarse = trim, fine = trim;
    auto command = Trim;
    command[0] = 1700;
    command[3] = 2000;
    for (int i=0; i < 100; ++i) coarse.advance(command, .001);
    for (int i=0; i < 200; ++i) fine.advance(command, .0005);
    check(coarse.thrust[0] > FrontTrim && coarse.thrust[0] < 17.5, "finite spool response");
    check(std::abs(coarse.thrust[0] - fine.thrust[0]) < 1e-10, "actuator timestep convergence");
    check(std::abs(coarse.angle[0] - .2) < 1e-9, "tilt rate bound");
    auto jam = coarse;
    const double locked = jam.angle[0];
    jam.advance(command, .01, 1);
    check(jam.angle[0] == locked, "jammed actuator changes its force axis");
    // Re-run the same expectation with specified external wiring faults.
    // Passing a corrupted mapping would invalidate the nominal sign check.
    auto motorPulse = Trim;
    motorPulse[0] += 100;
    auto response = [&](const Pulses &pulse, const Vec &v) {
        Actuators a;
        a.advance(pulse, .1);
        return loads(a,v,zero).torque - loads(trim,v,zero).torque;
    };
    check(response(motorPulse,zero).X() > 0, "left PWM did not increase roll moment");
    std::swap(motorPulse[0],motorPulse[1]);
    check(response(motorPulse,zero).X() < 0, "swapped front motor fault escaped");
    auto tailPulse = Trim;
    tailPulse[7] += 150;
    check(response(tailPulse,forward).Z() > 0, "left ruddervator PWM sign");
    tailPulse[7] = 3000 - tailPulse[7];
    check(response(tailPulse,forward).Z() < 0, "inverted V-tail fault escaped");
    std::cout << "PASS trim, motor arms, tilt direction, four surface moments, spool and step refinement\n";
}
