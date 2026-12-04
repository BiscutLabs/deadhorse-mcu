// Disarmed BMI270 SPI peer for the F01 resource fixture. All timing is in
// 8 MHz main-clock cycles. The firmware uses mode 0 and one dummy read byte.
#pragma once
#include <array>
#include <fstream>
#include <iterator>
#include <vector>

struct StartupSensor {
    std::vector<uint8_t> reference, frame;
    std::array<uint8_t,128> regs{};
    unsigned uploaded=0, address=0, resets=0;
    uint64_t resetAt=0, loadedAt=0;
    bool loading=false, addressed=false, statusRead=false, rejectInit=false;

    void load(const char *path) {
        std::ifstream f(path,std::ios::binary);
        reference.assign(std::istreambuf_iterator<char>(f), {});
        require(reference.size()==8192, "missing pinned sensor configuration");
        regs[0]=0x24; regs[0x7c]=1;
    }
    unsigned response(unsigned n, uint64_t cycle) const {
        if (n < 2 || frame.empty() || !(frame[0]&128)) return 0xa5;
        unsigned reg=(frame[0]&127)+n-2;
        if (reg==0x21) return loadedAt && cycle-loadedAt>=160000 && !rejectInit ? 1 : 0;
        return regs.at(reg);
    }
    void finish(uint64_t cycle) {
        require(frame.size()>=2 && frame.size()<=16, "startup SPI length");
        const unsigned cmd=frame.front(), first=frame[1], count=frame.size()-1;
        if (cmd&128) {
            require(frame.size()>=3, "missing SPI dummy byte");
            if (resets) require(cycle-resetAt>=16000, "SPI read during soft reset");
            if (cmd==0xa1) statusRead=(response(2,cycle)==1);
        } else if (cmd==0x7e) {
            require(count==1 && first==0xb6 && !resets, "unexpected sensor reset");
            ++resets; resetAt=cycle; regs.fill(0); regs[0]=0x24; regs[0x7c]=1;
        } else if (cmd==0x5b) {
            require(loading && count==2 && first<16 && !addressed, "configuration address framing");
            address=2*(first+16*frame[2]); addressed=true;
        } else if (cmd==0x5e) {
            require(addressed && address==uploaded && count==std::min(14u,8192-uploaded),
                    "configuration address/order");
            for (unsigned i=1;i<frame.size();++i)
                require(frame[i]==reference.at(uploaded++), "configuration byte mismatch");
            addressed=false;
        } else {
            require(resets && count==1 && (cmd==0x7c || cmd==0x59 || cmd==0x2f || cmd==0x7d),
                    "unexpected sensor write");
            if (cmd==0x59) {
                require(!(regs[0x7c]&1), "configuration with power save enabled");
                if (first&1) {
                    require(loading && uploaded==8192 && !addressed, "incomplete configuration");
                    loadedAt=cycle;
                }
                loading=!(first&1);
            }
            if (cmd==0x7d) require(statusRead, "axes enabled before successful init");
            regs[cmd]=first;
        }
    }
    bool ready() const {
        return resets==1 && uploaded==8192 && statusRead && (regs[0x7d]&6)==6;
    }
};
