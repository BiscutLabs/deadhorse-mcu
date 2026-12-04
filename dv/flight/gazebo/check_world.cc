// Exercise the real Gazebo transport, sensors, actuator service and physics.
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <iostream>
#include <limits>
#include <mutex>
#include <stdexcept>
#include <string>
#include <gz/math/Quaternion.hh>
#include <gz/msgs/boolean.pb.h>
#include <gz/msgs/double.pb.h>
#include <gz/msgs/double_v.pb.h>
#include <gz/msgs/fluid_pressure.pb.h>
#include <gz/msgs/float_v.pb.h>
#include <gz/msgs/imu.pb.h>
#include <gz/msgs/int32.pb.h>
#include <gz/msgs/magnetometer.pb.h>
#include <gz/msgs/navsat.pb.h>
#include <gz/msgs/odometry.pb.h>
#include <gz/msgs/vector3d.pb.h>
#include <gz/sim/TestFixture.hh>
#include <gz/transport/Node.hh>

namespace {
void require(bool condition, const char *detail) {
    if (!condition) throw std::runtime_error(detail);
}
struct Observations {
    gz::msgs::IMU imu;
    gz::msgs::Odometry odom;
    gz::msgs::FluidPressure pressure;
    gz::msgs::Magnetometer mag;
    gz::msgs::NavSat gnss;
    gz::msgs::Float_V loads;
    std::mutex lock;
    std::condition_variable changed;
    void onImu(const gz::msgs::IMU &value) {
        std::lock_guard guard(lock); imu = value; changed.notify_all();
    }
    void onPose(const gz::msgs::Odometry &value) {
        std::lock_guard guard(lock); odom = value; changed.notify_all();
    }
    void onPressure(const gz::msgs::FluidPressure &value) {
        std::lock_guard guard(lock); pressure = value; changed.notify_all();
    }
    void onMag(const gz::msgs::Magnetometer &value) {
        std::lock_guard guard(lock); mag = value; changed.notify_all();
    }
    void onGnss(const gz::msgs::NavSat &value) {
        std::lock_guard guard(lock); gnss = value; changed.notify_all();
    }
    void onLoads(const gz::msgs::Float_V &value) {
        std::lock_guard guard(lock); loads = value; changed.notify_all();
    }
    template<class T> static int64_t stamp(const T &msg) {
        return msg.header().stamp().sec()*1000000000LL + msg.header().stamp().nsec();
    }
    void wait(int64_t nanoseconds) {
        std::unique_lock guard(lock);
        require(changed.wait_for(guard, std::chrono::seconds(4), [&]{
            return stamp(imu) >= nanoseconds && stamp(odom) >= nanoseconds
                && stamp(loads) >= nanoseconds && loads.data_size() == 4;
        }), "missing time-stamped Gazebo IMU, odometry or physical loads");
    }
    void waitAncillary(int64_t nanoseconds) {
        std::unique_lock guard(lock);
        require(changed.wait_for(guard, std::chrono::seconds(4), [&]{
            return stamp(pressure) >= nanoseconds-20000000 && stamp(mag) >= nanoseconds-10000000
                && stamp(gnss) >= nanoseconds-100000000;
        }), "missing time-stamped Gazebo barometer, compass or GNSS");
    }
};
template<class T>
bool request(gz::transport::Node &node, const char *path, const T &msg) {
    gz::msgs::Boolean ack;
    bool result = false;
    require(node.Request(path, msg, 3000, ack, result) && result, "Gazebo service unavailable");
    return ack.data();
}
}

int main(int argc, char **argv) {
    if (argc != 3 && argc != 4) return 2;
    try {
        const std::string scenario = argv[2];
        const int refine = argc == 4 && std::string(argv[3]) == "half-step" ? 2 : 1;
        Observations data;
        gz::transport::Node node;
        gz::sim::TestFixture world(argv[1]);
        world.Finalize();
        require(node.Subscribe("/stallion/imu", &Observations::onImu, &data), "IMU subscription");
        require(node.Subscribe("/stallion/odometry", &Observations::onPose, &data), "odometry subscription");
        require(node.Subscribe("/stallion/pressure", &Observations::onPressure, &data), "pressure subscription");
        require(node.Subscribe("/stallion/mag", &Observations::onMag, &data), "compass subscription");
        require(node.Subscribe("/stallion/gnss", &Observations::onGnss, &data), "GNSS subscription");
        require(node.Subscribe("/stallion/loads", &Observations::onLoads, &data), "loads subscription");
        gz::msgs::Double_V pwm;
        require(!request(node, "/stallion/pwm", pwm), "incomplete PWM transaction accepted");
        for (double us : {1350.24,1350.24,1280.19,1000.,2000.,1500.,1500.,1500.,1500.})
            pwm.add_data(us);
        require(request(node, "/stallion/pwm", pwm), "trim pulse rejection");
        require(world.Server()->Run(true, 300*refine, false), "initial physics steps");
        // Transport carries simulation time; tolerate startup phase at the
        // boundary of one sensor sample. Neither rate nor data is inferred.
        data.wait(299000000);
        data.waitAncillary(299000000);
        {
            std::lock_guard guard(data.lock);
            require(std::abs(data.odom.pose().position().z()-3) < .005, "hover height drift");
            require(std::abs(data.imu.linear_acceleration().z()-9.80665) < .03, "level specific force");
            require(std::abs(data.loads.data(2)) < .001 && data.loads.data(3) < .01, "unexpected stationary wing load or flow");
            // Sea-level ISA pressure, minus the 3 m hydrostatic head.
            require(std::abs(data.pressure.pressure()-(101325-1.225*9.80665*3)) < 2, "level pressure in Pa");
            require(std::abs(data.gnss.latitude_deg()) < .000001 && std::abs(data.gnss.longitude_deg()) < .000001
                && std::abs(data.gnss.altitude()-3) < .01, "GNSS synthetic origin or altitude");
            // Harmonic interpolates its Earth field model when a geodetic
            // origin is provided. At 0N 0E the field points north and up.
            const auto &field = data.mag.field_tesla();
            const double intensity = std::hypot(field.x(), field.y(), field.z());
            require(intensity > .000020 && intensity < .000040 && field.y() > .000015 && field.z() > 0,
                "wrong units, axis convention or intensity for equatorial Gulf of Guinea field");
        }
        int sign = 0;
        bool tail = false, tilt = false;
        if (scenario == "left-motor" || scenario == "right-motor") {
            sign = scenario == "left-motor" ? 1 : -1;
            pwm.set_data(sign > 0 ? 0 : 1, 1450.24);
            require(request(node,"/stallion/pwm",pwm), "pulse step");
        } else if (scenario == "roll-positive" || scenario == "roll-negative") {
            sign = scenario == "roll-positive" ? 1 : -1;
            gz::msgs::Double impulse;
            impulse.set_data(.045 * sign);
            require(request(node,"/stallion/roll_impulse",impulse), "impulse rejection");
        } else if (scenario == "tail-left" || scenario == "tail-right") {
            tail = true;
            sign = scenario == "tail-left" ? 1 : -1;
            gz::msgs::Vector3d wind;
            wind.set_x(-12);
            require(request(node,"/stallion/wind",wind), "wind rejection");
            pwm.set_data(sign > 0 ? 7 : 8, 1700);
            require(request(node,"/stallion/pwm",pwm), "ruddervator step");
        } else if (scenario == "tilt" || scenario == "jammed-tilt") {
            tilt = true;
            pwm.set_data(3, 1800);
            pwm.set_data(4, 1200);
            if (scenario == "jammed-tilt") {
                gz::msgs::Int32 stuck;
                stuck.set_data(2);
                require(request(node,"/stallion/jam_tilt",stuck), "jam request");
            }
            require(request(node,"/stallion/pwm",pwm), "front tilt command");
        } else require(scenario == "hover", "unknown scenario");
        require(world.Server()->Run(true, 120*refine, false), "response physics steps");
        data.wait(419000000);
        std::unique_lock guard(data.lock);
        const auto &q = data.odom.pose().orientation();
        const gz::math::Quaterniond attitude(q.w(),q.x(),q.y(),q.z());
        const double roll = attitude.Roll();
        const double gyro = data.imu.angular_velocity().x();
        std::cout << "scenario=" << scenario << " imu_ns=" << data.stamp(data.imu)
                  << " odom_ns=" << data.stamp(data.odom) << " z_m=" << data.odom.pose().position().z()
                  << " roll_rad=" << roll << " gyro_x_rad_s=" << gyro
                  << " pitch_rad=" << attitude.Pitch() << " yaw_rad=" << attitude.Yaw()
                  << " pressure_pa=" << data.pressure.pressure() << " mag_x_t=" << data.mag.field_tesla().x()
                  << " mag_z_t=" << data.mag.field_tesla().z() << " gnss_alt_m=" << data.gnss.altitude()
                  << " pressure_ns=" << data.stamp(data.pressure) << " mag_ns=" << data.stamp(data.mag)
                  << " gnss_ns=" << data.stamp(data.gnss)
                  << " left_hinge_rad=" << data.loads.data(0) << " right_hinge_rad=" << data.loads.data(1)
                  << " wing_world_z_N=" << data.loads.data(2) << " airspeed_m_s=" << data.loads.data(3) << '\n';
        if (tail) {
            require(sign*attitude.Yaw() > .0003, "wrong ruddervator yaw moment");
        } else if (tilt) {
            require(data.odom.pose().position().x() > .001, "tilt produced no forward motion");
            require(data.loads.data(0) > .23 && data.loads.data(0) < .25, "missing physical left hinge response");
            if (scenario == "jammed-tilt") {
                require(std::abs(data.loads.data(1)) <= 32*std::numeric_limits<double>::epsilon(),
                        "jammed Gazebo hinge moved beyond solver roundoff");
                require(attitude.Yaw() < -.001, "missing jammed tilt asymmetry");
            }
            else require(std::abs(attitude.Yaw()) < .001, "symmetric tilt yaws");
            const double before = data.imu.linear_acceleration().x();
            guard.unlock();
            pwm.set_data(3,1000);
            pwm.set_data(4,2000);
            require(request(node,"/stallion/pwm",pwm), "back tilt command");
            require(world.Server()->Run(true, 160*refine, false), "back tilt physics steps");
            data.wait(579000000);
            guard.lock();
            require(data.imu.linear_acceleration().x() < before*.2, "back tilt failed to reduce forward thrust");
        } else if (sign) {
            require(sign * roll > .005 && sign * gyro > .04, "wrong sign or missing motion");
        } else {
            require(std::abs(roll) < .001 && std::abs(gyro) < .001, "hover rotates without disturbance");
        }
    } catch (const std::exception &e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
