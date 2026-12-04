// Step the Gazebo server only after receiving the previous actuator observation.
#include <gz/msgs/boolean.pb.h>
#include <gz/msgs/double.pb.h>
#include <gz/msgs/double_v.pb.h>
#include <gz/msgs/float_v.pb.h>
#include <gz/msgs/imu.pb.h>
#include <gz/msgs/odometry.pb.h>
#include <gz/msgs/world_control.pb.h>
#include <gz/transport/Node.hh>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <map>
#include <mutex>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>

namespace {
namespace msg = gz::msgs;
using namespace std::chrono_literals;
using Stamp = int64_t;
constexpr Stamp step_ns = 1000000;

Stamp stamp(const msg::Header &header) {
  return header.stamp().sec() * 1000000000LL + header.stamp().nsec();
}

class World {
 public:
  World() {
    if (!node.Subscribe("/stallion/imu", &World::onImu, this) ||
        !node.Subscribe("/stallion/odometry", &World::onOdom, this) ||
        !node.Subscribe("/stallion/loads", &World::onLoads, this))
      throw std::runtime_error("Cannot subscribe to Stallion sensors");
  }

  void run() {
    bool started = false;
    std::string line;
    while (std::getline(std::cin, line)) {
      std::istringstream input(line);
      std::string op;
      input >> op;
      if (op == "quit") return;
      const unsigned ticks = op == "step10" ? 10 : 1;
      if (started ? (op != "step" && op != "step10") : op != "start")
        throw std::runtime_error("Unexpected world command: " + op);
      msg::Double_V pwm;
      for (int i = 0; i < 9; ++i) {
        double us;
        if (!(input >> us) || !std::isfinite(us) || us < 900 || us > 2100)
          throw std::runtime_error("Expected nine measured pulse widths in us");
        pwm.add_data(us);
      }
      double impulse;
      if (!(input >> impulse) || !std::isfinite(impulse) || (input >> op))
        throw std::runtime_error("Invalid roll impulse or extra arguments");
      // Service discovery may take a moment on a freshly started server.
      if (!started) {
        bool ready = false;
        for (int i = 0; i < 30 && !ready; ++i) ready = call("/stallion/pwm", pwm, 1000);
        if (!ready) throw std::runtime_error("Stallion PWM service unavailable");
      } else if (!call("/stallion/pwm", pwm)) {
        throw std::runtime_error("Gazebo rejected applied PWM");
      }
      if (impulse != 0) {
        msg::Double request;
        request.set_data(impulse);
        if (!call("/stallion/roll_impulse", request))
          throw std::runtime_error("Gazebo rejected roll impulse");
      }
      // Bootstrap sensors in the paused world. Afterwards every step must
      // produce the exact next IMU and odometry stamp, including after faults.
      bool received = false;
      for (int attempt = 0; attempt < (started ? 1 : 50); ++attempt) {
        msg::WorldControl control;
        control.set_pause(true);
        control.set_multi_step(ticks);
        if (!call("/world/stallion_hil/control", control))
          throw std::runtime_error("Gazebo rejected step");
        std::unique_lock<std::mutex> lock(mutex);
        Stamp next = -1;
        auto matched = [&] {
          for (auto const &[t, sample] : imus) {
            if (odoms.count(t) && loads.count(t) && (started ? t == previous + ticks * step_ns : t > 0)) {
              next = t;
              return true;
            }
          }
          return false;
        };
        if (!changed.wait_for(lock, started ? 2s : 100ms, matched)) continue;
        const auto &imu = imus.at(next);
        const auto &odom = odoms.at(next);
        std::cout << std::setprecision(17) << next;
        vector(imu.linear_acceleration());
        vector(imu.angular_velocity());
        vector(odom.pose().position());
        auto &q = odom.pose().orientation();
        std::cout << ' ' << q.w() << ' ' << q.x() << ' ' << q.y() << ' ' << q.z();
        vector(odom.twist().angular());
        const auto &airframe = loads.at(next);
        if (airframe.data_size() != 4) throw std::runtime_error("Incomplete articulated plant observation");
        for (auto value : airframe.data()) std::cout << ' ' << value;
        std::cout << std::endl;
        previous = next;
        imus.erase(imus.begin(), imus.upper_bound(next));
        odoms.erase(odoms.begin(), odoms.upper_bound(next));
        loads.erase(loads.begin(), loads.upper_bound(next));
        received = true;
        break;
      }
      if (!received) throw std::runtime_error("Missing synchronized IMU/odometry simulation timestamp");
      started = true;
    }
  }

 private:
  template<class Request> bool call(const std::string &service, const Request &request,
                                    unsigned timeout = 2000) {
    msg::Boolean reply;
    bool accepted = false;
    return node.Request(service, request, timeout, reply, accepted) && accepted && reply.data();
  }
  static void vector(const msg::Vector3d &v) {
    std::cout << ' ' << v.x() << ' ' << v.y() << ' ' << v.z();
  }
  void onImu(const msg::IMU &sample) {
    std::lock_guard<std::mutex> lock(mutex);
    imus[stamp(sample.header())] = sample;
    changed.notify_all();
  }
  void onOdom(const msg::Odometry &sample) {
    std::lock_guard<std::mutex> lock(mutex);
    odoms[stamp(sample.header())] = sample;
    changed.notify_all();
  }
  void onLoads(const msg::Float_V &sample) {
    std::lock_guard<std::mutex> lock(mutex);
    loads[stamp(sample.header())] = sample;
    changed.notify_all();
  }
  Stamp previous = -1;
  std::mutex mutex;
  std::condition_variable changed;
  std::map<Stamp, msg::IMU> imus;
  std::map<Stamp, msg::Odometry> odoms;
  std::map<Stamp, msg::Float_V> loads;
  gz::transport::Node node;
};
}  // namespace

int main() {
  try { World world; world.run(); }
  catch (const std::exception &error) { std::cerr << error.what() << '\n'; return 1; }
}
