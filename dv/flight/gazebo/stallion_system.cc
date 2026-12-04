#include "stallion_forces.hh"
#include "live_link.hh"
#include <mutex>
#include <stdexcept>
#include <utility>
#include <gz/msgs/boolean.pb.h>
#include <gz/msgs/double.pb.h>
#include <gz/msgs/double_v.pb.h>
#include <gz/msgs/float_v.pb.h>
#include <gz/msgs/int32.pb.h>
#include <gz/msgs/vector3d.pb.h>
#include <gz/plugin/Register.hh>
#include <gz/sim/Joint.hh>
#include <gz/sim/Link.hh>
#include <gz/sim/Model.hh>
#include <gz/sim/System.hh>
#include <gz/sim/Util.hh>
#include <gz/transport/Node.hh>

namespace stallion {
class Plant final : public gz::sim::System, public gz::sim::ISystemConfigure,
                    public gz::sim::ISystemPreUpdate, public gz::sim::ISystemPostUpdate,
                    public gz::sim::ISystemReset {
    gz::transport::Node node;
    gz::transport::Node::Publisher loadsPub;
    gz::sim::Link body;
    std::array<gz::sim::Joint, 6> joints;
    std::mutex mutex;
    Pulses targets = Trim;
    Vec wind;
    Actuators actuators;
    double rollImpulse = 0;
    int jammedTilt = 0;
    bool ready = false;
    double wingVerticalForce = 0, airSpeed = 0;
    std::unique_ptr<LiveLink> live;

    bool pwm(const gz::msgs::Double_V &request, gz::msgs::Boolean &ack) {
        Pulses next;
        if (request.data_size() != static_cast<int>(next.size())) return true;
        for (size_t i = 0; i < next.size(); ++i) {
            next[i] = request.data(i);
            if (!std::isfinite(next[i]) || next[i] < 900 || next[i] > 2100) return true;
        }
        std::lock_guard lock(mutex);
        targets = next;
        ack.set_data(true);
        return true;
    }

    bool impulse(const gz::msgs::Double &request, gz::msgs::Boolean &ack) {
        std::lock_guard lock(mutex);
        if (std::isfinite(request.data()) && rollImpulse == 0) {
            rollImpulse = request.data();
            ack.set_data(true);
        }
        return true;
    }

    bool setWind(const gz::msgs::Vector3d &request, gz::msgs::Boolean &ack) {
        Vec next(request.x(), request.y(), request.z());
        if (next.IsFinite()) {
            std::lock_guard lock(mutex);
            wind = next;
            ack.set_data(true);
        }
        return true;
    }

    bool jam(const gz::msgs::Int32 &request, gz::msgs::Boolean &ack) {
        if (request.data() >= 0 && request.data() <= 2) {
            std::lock_guard lock(mutex);
            jammedTilt = request.data();
            ack.set_data(true);
        }
        return true;
    }

  public:
    void Configure(const gz::sim::Entity &entity, const std::shared_ptr<const sdf::Element> &settings,
                   gz::sim::EntityComponentManager &ecm, gz::sim::EventManager &) override {
        if (settings->HasElement("live_port")) {
            live=std::make_unique<LiveLink>(settings->Get<unsigned>("live_port"),
                                std::stoull(settings->Get<std::string>("session")),
                                settings->HasElement("navigation") && settings->Get<bool>("navigation"));
            targets=Parked;
            actuators.thrust.fill(0);
        }
        gz::sim::Model model(entity);
        body = gz::sim::Link(model.LinkByName(ecm, "body"));
        if (!body.Valid(ecm)) throw std::runtime_error("Stallion body link missing");
        body.EnableVelocityChecks(ecm);
        const std::array<const char*,6> names{
            "tilt_l", "tilt_r", "aileron_l", "aileron_r", "tail_l", "tail_r"};
        for (size_t i = 0; i < joints.size(); ++i) {
            joints[i] = gz::sim::Joint(model.JointByName(ecm, names[i]));
            if (!joints[i].Valid(ecm)) throw std::runtime_error(std::string("Missing joint ") + names[i]);
            joints[i].SetEffortLimits(ecm, {{-1., 1.}});
            if (i < 2 || live) joints[i].EnablePositionCheck(ecm);
        }
        ready = (live || node.Advertise("/stallion/pwm", &Plant::pwm, this)) &&
                node.Advertise("/stallion/roll_impulse", &Plant::impulse, this) &&
                node.Advertise("/stallion/wind", &Plant::setWind, this) &&
                node.Advertise("/stallion/jam_tilt", &Plant::jam, this);
        if (!ready) throw std::runtime_error("Stallion transport service already active");
        loadsPub = node.Advertise<gz::msgs::Float_V>("/stallion/loads");
    }

    void Reset(const gz::sim::UpdateInfo &, gz::sim::EntityComponentManager &) override {
        std::lock_guard lock(mutex);
        targets = Trim;
        actuators = Actuators{};
        if (live) {
            live->reset();
            targets=Parked;
            actuators.thrust.fill(0);
        }
        rollImpulse = 0;
        jammedTilt = 0;
        wind = Vec::Zero;
    }

    void PreUpdate(const gz::sim::UpdateInfo &update, gz::sim::EntityComponentManager &ecm) override {
        if (!ready || update.paused || update.dt <= std::chrono::nanoseconds::zero()) return;
        if (live) targets=live->tick(std::chrono::duration_cast<std::chrono::nanoseconds>(update.simTime).count(),
                                      std::chrono::duration_cast<std::chrono::nanoseconds>(update.dt).count());
        const double dt = std::chrono::duration<double>(update.dt).count();
        const auto orientation = gz::sim::worldPose(body.Entity(), ecm).Rot();
        Vec air, omega;
        double impulse;
        {
            std::lock_guard lock(mutex);
            actuators.advance(targets, dt, jammedTilt);
            air = body.WorldLinearVelocity(ecm).value_or(Vec::Zero) - wind;
            impulse = std::exchange(rollImpulse, 0);
        }
        omega = body.WorldAngularVelocity(ecm).value_or(Vec::Zero);
        Vec wing;
        Wrench w = loads(actuators, orientation.RotateVectorReverse(air),
                         orientation.RotateVectorReverse(omega), &wing);
        wingVerticalForce = orientation.RotateVector(wing).Z();
        airSpeed = air.Length();
        w.torque.X() += impulse/dt;
        body.AddWorldWrench(ecm, orientation.RotateVector(w.force), orientation.RotateVector(w.torque));
        // The hinge frame Y follows the surface span. Negative angle puts the
        // trailing edge down. Forward rotor tilt is positive about body Y.
        for (size_t i = 0; i < joints.size(); ++i) {
            joints[i].ResetPosition(ecm, {i < 2 ? actuators.angle[i] : -actuators.angle[i]});
            // Servo holds the current rate-limited position against loads
            // during this integration step, including a mechanically jammed hinge.
            joints[i].SetVelocity(ecm, {0.0});
        }
    }

    void PostUpdate(const gz::sim::UpdateInfo &update, const gz::sim::EntityComponentManager &ecm) override {
        if (update.paused) return;
        if (live && update.dt>std::chrono::nanoseconds::zero()) {
            LiveState state;
            state.simNs=std::chrono::duration_cast<std::chrono::nanoseconds>(update.simTime).count();
            const auto pose=gz::sim::worldPose(body.Entity(),ecm);
            const auto linear=body.WorldLinearVelocity(ecm), angular=body.WorldAngularVelocity(ecm);
            if (!linear || !angular) return;
            for (unsigned i=0;i<3;++i) {
                state.position[i]=pose.Pos()[i]; state.linear[i]=(*linear)[i]; state.angular[i]=(*angular)[i];
            }
            state.quaternion[0]=pose.Rot().W(); state.quaternion[1]=pose.Rot().X();
            state.quaternion[2]=pose.Rot().Y(); state.quaternion[3]=pose.Rot().Z();
            for (unsigned i=0;i<joints.size();++i) {
                auto position=joints[i].Position(ecm);
                if (!position || position->empty()) return;
                state.joints[i]=position->front();
            }
            state.wing=wingVerticalForce; state.airspeed=airSpeed;
            live->post(state);
        }
        if (!loadsPub.HasConnections()) return;
        const auto left = joints[0].Position(ecm), right = joints[1].Position(ecm);
        if (!left || !right || left->empty() || right->empty()) return;
        gz::msgs::Float_V obs;
        const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(update.simTime).count();
        auto *stamp = obs.mutable_header()->mutable_stamp();
        stamp->set_sec(ns / 1000000000);
        stamp->set_nsec(ns % 1000000000);
        obs.add_data(left->front());
        obs.add_data(right->front());
        obs.add_data(wingVerticalForce);
        obs.add_data(airSpeed);
        loadsPub.Publish(obs);
    }
};
}

GZ_ADD_PLUGIN(stallion::Plant, gz::sim::System, gz::sim::ISystemConfigure,
              gz::sim::ISystemPreUpdate, gz::sim::ISystemPostUpdate, gz::sim::ISystemReset)
