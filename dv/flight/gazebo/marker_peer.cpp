// Boot arbitrary NOR bytes through the production 32 KiB SoC and score nine timer pins.
#include "VFlightIoProbe.h"
#include "../../soc/boot/nor.hpp"
#include <algorithm>
#include <array>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>

int main(int argc,char **argv) try {
    if (argc!=3 && (argc!=4 || std::string(argv[3])!="--full-window"))
        throw std::runtime_error("usage: marker-peer image.flash base_us [--full-window]");
    std::ifstream in(argv[1],std::ios::binary);
    Nor flash(std::vector<uint8_t>((std::istreambuf_iterator<char>(in)),{}));
    if (flash.bytes.size()!=65536) throw std::runtime_error("expected complete bench flash");
    const unsigned base=std::stoul(argv[2]), ticks_us=96;
    VerilatedContext ctx;
    VFlightIoProbe d(&ctx);
    d.oscIn=d.aonClockIn=d.aonClockSelect=d.porBypass=d.model_lfClock=d.model_porReference=0;
    d.externalReset_n=1;d.model_supplyMv=0;
    d.pins_uartRx_0=d.pins_uartRx_1=d.pins_uartRx_2=d.pins_i2cSclIn=d.pins_i2cSdaIn=1;
    d.pins_aonExtraIn=d.pins_inactive_gpioIn=d.pins_spiMiso=d.pins_inactive_imuDrdy=0;
    d.pins_inactive_jtagTms=1;d.pins_inactive_qspiDqIn=2;
    d.eval();
    std::array<unsigned,9> rises{},counts{};
    unsigned previous=0;
    const bool full_window=argc==4;
    const unsigned limit_ticks=full_window ? 384000000 : 9600000;
    for (unsigned tick=1;tick<limit_ticks;++tick) {
        if (tick==15001) d.model_supplyMv=3300;
        d.oscIn=d.oscEn?!d.oscIn:0;
        if (tick%1500==0) d.model_lfClock=!d.model_lfClock;
        if (tick%48==0) d.model_porReference=!d.model_porReference;
        d.eval();
        d.pins_inactive_qspiDqIn=flash.update(d.pins_inactive_qspiCs_n&1,d.pins_inactive_qspiSclk,
                                              d.pins_inactive_qspiDqOut,d.pins_inactive_qspiDqEnable);
        d.eval();ctx.timeInc(1);
        unsigned oe=d.pins_inactive_actuatorEnable, pins=d.pins_inactive_actuatorOut&oe;
        if (oe!=0 && oe!=511) throw std::runtime_error("partial marker enable");
        for(unsigned ch=0;ch<9;++ch) {
            unsigned mask=1u<<ch;
            if ((pins&mask) && !(previous&mask)) {
                if (rises[ch] && tick-rises[ch]!=4000*ticks_us) throw std::runtime_error("PWM period");
                rises[ch]=tick;
            }
            if (!(pins&mask) && (previous&mask)) {
                if (tick-rises[ch]!=(base+ch*5)*ticks_us) throw std::runtime_error("PWM marker width");
                ++counts[ch];
            }
        }
        previous=pins;
        if (*std::min_element(counts.begin(),counts.end())>=3) {
            if (full_window) {
                // Independent NOR model reports 0xff at every address beyond its 64 KiB backing.
                for (unsigned addr : {0x1000u,0x9000u,0x11000u,0x88fcu})
                    if (std::find(flash.readAddresses.begin(),flash.readAddresses.end(),addr)==flash.readAddresses.end())
                        throw std::runtime_error("missing expected ROM read at "+std::to_string(addr));
            }
            std::cout<<"PASS base_us="<<base<<" step_us=5 channels=9 period_us=4000 frames=3 oe=511"
                     <<" observed_after_us="<<tick/ticks_us<<" nor_reads="<<flash.reads<<"\n";
            return 0;
        }
    }
    throw std::runtime_error("missing boot or marker output");
} catch (const std::exception &error) {
    std::cerr<<error.what()<<"\n"; return 1;
}
