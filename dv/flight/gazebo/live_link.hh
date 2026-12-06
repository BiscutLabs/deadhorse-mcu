// Linux side of the local live Gazebo bench. Wire records are little-endian
// IEEE binary32 on the pinned amd64 simulator image. See live.md.
#pragma once
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <ctime>
#include <iterator>
#include <map>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <arpa/inet.h>
#include <sys/socket.h>
#include <unistd.h>
#include <gz/msgs/cameratrack.pb.h>
#include <gz/msgs/fluid_pressure.pb.h>
#include <gz/msgs/imu.pb.h>
#include <gz/msgs/navsat.pb.h>
#include <gz/transport/Node.hh>
#include "unalaska_forces.hh"

namespace stallion {
constexpr Pulses Parked = unalaska::Parked;
inline uint64_t rawNs() {
    timespec value{};
    clock_gettime(CLOCK_MONOTONIC_RAW, &value);
    return uint64_t(value.tv_sec)*1000000000 + value.tv_nsec;
}

#pragma pack(push,1)
struct LiveCommand {
    char tag[4];
    uint64_t session, seq, hostNs, sourceNs;
    uint16_t pwm[9];
};
struct LiveState {
    char tag[4]{'S','L','S','1'};
    uint64_t session{}, seq{}, simNs{}, deadlineNs{}, postNs{}, sendNs{};
    uint64_t receivedSeq{}, appliedSeq{}, receiveNs{}, commandHostNs{};
    uint32_t flags{}, rejected{}, superseded{};
    uint16_t pwm[9]{};
    float accel[3]{}, gyro[3]{}, position[3]{}, quaternion[4]{},
          linear[3]{}, angular[3]{}, joints[6]{}, wing{}, airspeed{};
};
struct PressureState {
    LiveState state;
    uint64_t pressureSimNs=UINT64_MAX;
    double pressurePa=0;
};
struct NavFix {
    uint64_t stamp=UINT64_MAX;
    double latitude{}, longitude{}, altitude{}, eastVelocity{}, northVelocity{};
};
struct NavigationState {
    PressureState state;
    NavFix fix;
};
#pragma pack(pop)
static_assert(sizeof(LiveCommand)==54 && sizeof(LiveState)==222 && sizeof(PressureState)==238);
static_assert(sizeof(NavigationState)==286);

class LiveLink {
    int fd = -1;
    uint64_t token, deadline = 0;
    Pulses parked = Parked;
    uint64_t paceSeq = 0, paceAt = 0, viewSeq = 0, simResetSeq = 0;
    int fasterPpm = 0;
    sockaddr_in peer{};
    LiveCommand latest{};
    bool hasPeer = false, withPressure = false, stale = true, enabled = false, simResetPending = false;
    bool navigationAvailable, withNavigation = false;
    uint64_t receivedNs = 0, frameFloor = 0, resetNs = 0;
    uint32_t rejected = 0, superseded = 0;
    using Axes = std::array<float,6>;
    std::mutex mutex;
    std::map<uint64_t,Axes> samples;
    std::map<uint64_t,LiveState> states;
    std::map<uint64_t,double> pressures;
    std::map<uint64_t,NavFix> fixes;
    // Destroy the subscriber before its callbacks' shared state and socket.
    gz::transport::Node imuNode;
    gz::transport::Node::Publisher trackPub;

    void emit(LiveState state, const Axes &axes) {
        std::copy_n(axes.begin(),3,state.accel);
        std::copy_n(axes.begin()+3,3,state.gyro);
        state.sendNs = rawNs();
        const auto *destination=reinterpret_cast<const sockaddr*>(&peer);
        if (!withPressure) {
            sendto(fd,&state,sizeof(state),MSG_DONTWAIT,destination,sizeof(peer));
            return;
        }
        state.tag[3]='2';
        PressureState packet{state};
        auto p=pressures.upper_bound(state.simNs);
        if (p!=pressures.begin()) {
            --p;
            packet.pressureSimNs=p->first;
            packet.pressurePa=p->second;
        }
        if (withNavigation) {
            packet.state.tag[3]='3';
            NavigationState navigation{packet, {}};
            auto fix=fixes.upper_bound(state.simNs);
            if (fix!=fixes.begin()) navigation.fix=std::prev(fix)->second;
            sendto(fd,&navigation,sizeof(navigation),MSG_DONTWAIT,destination,sizeof(peer));
            return;
        }
        sendto(fd,&packet,sizeof(packet),MSG_DONTWAIT,destination,sizeof(peer));
    }
    void gnss(const gz::msgs::NavSat &msg) {
        const auto &stamp=msg.header().stamp();
        const uint64_t ns=uint64_t(stamp.sec())*1000000000+stamp.nsec();
        std::lock_guard guard(mutex);
        fixes[ns]={ns,msg.latitude_deg(),msg.longitude_deg(),msg.altitude(),
                   msg.velocity_east(),msg.velocity_north()};
        if (fixes.size()>32) fixes.erase(fixes.begin());
    }
    void pressure(const gz::msgs::FluidPressure &msg) {
        const auto &stamp=msg.header().stamp();
        const uint64_t ns=uint64_t(stamp.sec())*1000000000+stamp.nsec();
        std::lock_guard guard(mutex);
        pressures[ns]=msg.pressure();
        if (pressures.size()>32) pressures.erase(pressures.begin());
    }
    void imu(const gz::msgs::IMU &msg) {
        const auto &stamp = msg.header().stamp();
        const uint64_t ns = uint64_t(stamp.sec())*1000000000 + stamp.nsec();
        const auto &a = msg.linear_acceleration(), &g = msg.angular_velocity();
        Axes axes{float(a.x()),float(a.y()),float(a.z()),float(g.x()),float(g.y()),float(g.z())};
        std::lock_guard guard(mutex);
        const auto state = states.find(ns);
        if (state != states.end()) {
            emit(state->second,axes);
            states.erase(state);
        } else {
            samples[ns] = axes;
            if (samples.size()>32) samples.erase(samples.begin());
        }
    }
    void receive() {
        bool updated = false;
        for (unsigned i=0; i<64; ++i) {
            LiveCommand next{};
            sockaddr_in from{};
            socklen_t len=sizeof(from);
            ssize_t n=recvfrom(fd,&next,sizeof(next),MSG_DONTWAIT|MSG_TRUNC,
                               reinterpret_cast<sockaddr*>(&from),&len);
            if (n<0) break;
            if (n!=sizeof(next) || next.session!=token) {++rejected; continue;}
            const bool pressureHello=std::memcmp(next.tag,"SLH2",4)==0;
            const bool navHello=navigationAvailable && std::memcmp(next.tag,"SLH3",4)==0;
            if (navHello || pressureHello || std::memcmp(next.tag,"SLH1",4)==0) {
                if (!hasPeer) { peer=from; withNavigation=navHello; withPressure=navHello||pressureHello; hasPeer=true; }
                else if (from.sin_port!=peer.sin_port || from.sin_addr.s_addr!=peer.sin_addr.s_addr) ++rejected;
                continue;
            }
            const uint64_t now=rawNs();
            if (!hasPeer || from.sin_port!=peer.sin_port || from.sin_addr.s_addr!=peer.sin_addr.s_addr || !next.hostNs ||
                next.sourceNs<resetNs || next.sourceNs>now || now-next.sourceNs>=100000000) {++rejected; continue;}
            if (std::memcmp(next.tag,"SLC1",4)==0) {
                if (next.seq<=paceSeq || next.pwm[0]>4000 ||
                    std::any_of(std::begin(next.pwm)+1,std::end(next.pwm),[](auto v){return v!=0;})) {++rejected; continue;}
                fasterPpm=int(next.pwm[0])-2000;
                paceSeq=next.seq;
                paceAt=now;
                continue;
            }
            if (std::memcmp(next.tag,"SLV1",4)==0) {
                if (next.seq<=viewSeq ||
                    std::any_of(std::begin(next.pwm)+3,std::end(next.pwm),[](auto v){return v!=0;})) {++rejected; continue;}
                viewSeq=next.seq;
                gz::msgs::CameraTrack msg;
                msg.set_track_mode(gz::msgs::CameraTrack::FOLLOW);
                msg.mutable_follow_target()->set_name("stallion");
                auto *offset=msg.mutable_follow_offset();
                offset->set_x(std::clamp((int(next.pwm[0])-32768)*0.001,-30.0,30.0));
                offset->set_y(std::clamp((int(next.pwm[1])-32768)*0.001,-30.0,30.0));
                offset->set_z(std::clamp((int(next.pwm[2])-32768)*0.001,-30.0,30.0));
                msg.set_follow_pgain(1.0);
                msg.set_track_pgain(1.0);
                trackPub.Publish(msg);
                continue;
            }
            if (std::memcmp(next.tag,"SLR1",4)==0) {
                if (next.seq<=simResetSeq ||
                    std::any_of(std::begin(next.pwm),std::end(next.pwm),[](auto v){return v!=0;})) {++rejected; continue;}
                simResetSeq=next.seq;
                simResetPending=true;
                continue;
            }
            if (std::memcmp(next.tag,"SLP1",4)!=0 || next.seq<=frameFloor) {++rejected; continue;}
            const bool off=std::all_of(std::begin(next.pwm),std::end(next.pwm),[](auto w){return !w;});
            const bool on=std::all_of(std::begin(next.pwm),std::end(next.pwm),[](auto w){return w>=900 && w<=2100;});
            if (!off && !on) {++rejected; continue;}
            if (updated) ++superseded;
            updated=true;
            latest=next;
            frameFloor=next.seq;
            enabled=on;
            receivedNs=now;
        }
    }
  public:
    LiveLink(uint16_t port,uint64_t session,bool navigation,Pulses parkedPulses=Parked)
        : token(session), parked(parkedPulses), navigationAvailable(navigation) {
        sockaddr_in address{};
        address.sin_family=AF_INET;
        address.sin_port=htons(port);
        address.sin_addr.s_addr=htonl(INADDR_ANY);
        fd=socket(AF_INET,SOCK_DGRAM|SOCK_CLOEXEC,0);
        if (fd<0 || bind(fd,reinterpret_cast<sockaddr*>(&address),sizeof(address))<0) {
            if(fd>=0) close(fd);
            throw std::runtime_error("Cannot bind the live bench UDP endpoint");
        }
        if (!imuNode.Subscribe("/stallion/imu",&LiveLink::imu,this) ||
            !imuNode.Subscribe("/stallion/pressure",&LiveLink::pressure,this) ||
            (navigation && !imuNode.Subscribe("/stallion/gnss",&LiveLink::gnss,this))) {
            close(fd);
            throw std::runtime_error("Cannot subscribe to native Gazebo bench sensors");
        }
        trackPub=imuNode.Advertise<gz::msgs::CameraTrack>("/gui/track");
    }
    ~LiveLink() {
        if (navigationAvailable) imuNode.Unsubscribe("/stallion/gnss");
        imuNode.Unsubscribe("/stallion/pressure"); imuNode.Unsubscribe("/stallion/imu"); close(fd);
    }
    void reset() {
        std::lock_guard guard(mutex);
        deadline=receivedNs=paceAt=viewSeq=simResetSeq=0;
        fasterPpm=0;
        resetNs=rawNs();
        latest={};
        stale=true; enabled=false; simResetPending=false;
        samples.clear(); states.clear(); pressures.clear(); fixes.clear();
    }
    bool consumeReset() {
        const bool pending = simResetPending;
        simResetPending = false;
        return pending;
    }
    Pulses tick(uint64_t /*simNs*/,uint64_t dtNs) {
        uint64_t now=rawNs();
        if (!deadline) deadline=now;
        if (!paceAt || now-paceAt>=2000000000) fasterPpm=0;
        // Advance the absolute wall deadline. DART and the IMU retain their fixed simulation step.
        deadline+=dtNs*(1000000-fasterPpm)/1000000;
        while(now<deadline) {
            std::this_thread::sleep_for(std::chrono::nanoseconds(deadline-now));
            now=rawNs();
        }
        receive();
        stale=!receivedNs || rawNs()-receivedNs>=100000000;
        Pulses output=parked;
        if (enabled && !stale) std::copy_n(latest.pwm,9,output.begin());
        return output;
    }
    void post(LiveState state) {
        if (!hasPeer) return;
        state.session=token;
        state.seq=state.simNs/2000000;
        state.deadlineNs=deadline;
        state.postNs=rawNs();
        state.receivedSeq=latest.seq;
        state.appliedSeq=stale?0:latest.seq;
        state.receiveNs=receivedNs;
        state.commandHostNs=latest.hostNs;
        state.flags=(unsigned(enabled && !stale)) | (unsigned(stale)<<1);
        state.rejected=rejected;
        state.superseded=superseded;
        if (enabled && !stale) std::copy_n(latest.pwm,9,state.pwm);
        std::lock_guard guard(mutex);
        auto sample=samples.find(state.simNs);
        if (sample!=samples.end()) {
            emit(state,sample->second);
            samples.erase(sample);
        } else {
            states[state.simNs]=state;
            if(states.size()>32) states.erase(states.begin());
        }
    }
};
}
