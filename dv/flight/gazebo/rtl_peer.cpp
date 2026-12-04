// Feed an ABI3-booted production SoC exclusively at its sensor pins. PWM
// answers are decoded independently from rising/falling edges and all nine OEs.
#include "VFlightIoProbe.h"
#include "../../soc/boot/nor.hpp"
#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

static void check(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

static constexpr unsigned all = 0x1ff;
static constexpr uint64_t ticks_per_us = 96;
#include "bench_observer.hpp"

int main(int argc, char **argv) try {
    check(argc == 5 || argc == 9, "rtl-peer FLASH READ_PC FAULT_PC RX_BASE [CSV CONTROL_PC STACK_TOP STACK_BOTTOM]");
    BenchObserver bench(argc, argv);
    const bool benchmark=bench.log.is_open();
    std::ifstream flash(argv[1], std::ios::binary);
    Nor nor(std::vector<uint8_t>((std::istreambuf_iterator<char>(flash)), {}));
    check(nor.bytes.size() == 65536, "wrong flash length");
    const auto read_pc = std::stoul(argv[2], nullptr, 16);
    const auto fault_pc = std::stoul(argv[3], nullptr, 16);
    const auto rx_base = std::stoul(argv[4], nullptr, 16);
    VerilatedContext context;
    VFlightIoProbe d(&context);
    d.oscIn=0; d.aonClockIn=0; d.aonClockSelect=0; d.porBypass=0; d.externalReset_n=1;
    d.model_lfClock=0; d.model_porReference=0; d.model_supplyMv=0;
    d.pins_uartRx_0=1; d.pins_uartRx_1=1; d.pins_uartRx_2=1;
    d.pins_i2cSclIn=1; d.pins_i2cSdaIn=1; d.pins_aonExtraIn=0;
    d.pins_inactive_gpioIn=0; d.pins_inactive_jtagTms=1; d.pins_inactive_qspiDqIn=2;
    d.pins_spiMiso=0; d.pins_inactive_imuDrdy=0; d.eval();
    uint64_t cycles=0, read_start=0, burst_start=0, published=0, last_progress=0, last_sclk=0;
    unsigned bits=0, command=0, mosi_byte=0, seq=0, transfer_cycles=0, got=0, prev_value=0;
    bool prev_cs=true, prev_clk=false, ready=false, awaiting_input=false, supplied=false;
    bool testing_stale=false, stopped=false;
    uint64_t last_burst_end=0, disabled_tick=0;
    std::array<unsigned,16> bytes{};
    std::array<uint64_t,9> rise{};
    std::array<unsigned,9> widths{};
    for (uint64_t tick=1;; ++tick) {
        if (awaiting_input) {
            std::string line;
            if (!std::getline(std::cin, line)) break;
            if (!line.empty() && line.back()=='\r') line.pop_back();
            if (line=="quit") break;
            if (line=="stale") {
                check(last_burst_end && d.pins_inactive_actuatorEnable==all, "stale test needs active PWM");
                testing_stale=true; awaiting_input=false; last_progress=tick;
            } else {
                std::istringstream in(line);
                for (unsigned i=0;i<6;i++) {
                    int value;
                    check(bool(in>>value) && value>=-32768 && value<=32767, "expected 6 signed int16 sensor axes");
                    const uint16_t raw=static_cast<uint16_t>(value);
                    bytes[2+2*i]=raw&255;
                    bytes[3+2*i]=raw>>8;
                }
                std::string extra;
                check(!(in>>extra), "extra input after 6 axes");
                bytes[14]=(seq*128/5)&255; bytes[15]=((seq*128/5)>>8)&255;
                awaiting_input=false; supplied=true; d.pins_inactive_imuDrdy=1; last_progress=tick;
                if (benchmark) bench.begin(cycles);
            }
        }
        uint64_t deadline=testing_stale ? 2'010'000*ticks_per_us :
                          ready ? 20'000*ticks_per_us : 130'000'000;
        if (tick-last_progress >= deadline) {
            std::cerr<<"pc "<<std::hex<<d.rvfi_pc_rdata<<" oe "<<d.pins_inactive_actuatorEnable
                     <<std::dec<<" burst "<<burst_start<<" bytes "<<got<<" published "<<published
                     <<" supplied "<<supplied<<"\n";
            throw std::runtime_error("boot / PWM deadline expired");
        }
        bool main_before=d.status_mainLevel, write=d.dmaWrite;
        unsigned addr=d.dmaAddress, mask=d.dmaMask, data=d.dmaData;
        if (tick==15001) d.model_supplyMv=3300;
        d.oscIn=d.oscEn ? !d.oscIn : 0;
        if (!(tick%1500)) d.model_lfClock=!d.model_lfClock;
        if (!(tick%48)) d.model_porReference=!d.model_porReference;
        d.eval();
        d.pins_inactive_qspiDqIn=nor.update(d.pins_inactive_qspiCs_n&1, d.pins_inactive_qspiSclk,
                                            d.pins_inactive_qspiDqOut,d.pins_inactive_qspiDqEnable);
        bool cs=d.pins_spiCs_n&1, clk=d.pins_spiSclk;
        if (!cs) check(d.pins_spiEnable,"sensor selected while SPI outputs disabled");
        if (!cs && prev_cs) {
            check(!disabled_tick, "SPI restarted after stale cutoff");
            bits=0;command=0;mosi_byte=0;last_sclk=0;
        }
        if (!cs && !prev_clk && clk) {
            if (last_sclk) check(tick-last_sclk==72, "SPI clock period differs from 0.75 us");
            last_sclk=tick;
            mosi_byte=(mosi_byte<<1)|d.pins_spiMosi;
            if (++bits%8==0) {
                if (bits==8) {
                    command=mosi_byte;
                    if (benchmark) bench.command(command, read_start);
                    check(command==0x80 || command==0x83 || command==0x8c, "unexpected BMI270 read address");
                    if (command==0x8c) {
                        check(supplied && read_start && !burst_start, "new burst without fresh input");
                        burst_start=read_start; got=0;
                    }
                } else check(mosi_byte==0, "unexpected transmitted BMI270 data");
                mosi_byte=0;
            }
        }
        if (!cs && (!clk || prev_cs) && bits<128) {
            unsigned n=bits/8;
            unsigned value=command==0x8c ? bytes[n] :
                           n!=2 ? 0 : command==0x80 ? 0x24 : supplied ? 0xc0 : 0;
            d.pins_spiMiso=(value>>(7-(bits%8)))&1;
        }
        if (cs && !prev_cs) {
            check(bits==(command==0x8c ? 128u:24u),"bad SPI transaction length");
            if (command==0x8c) {
                supplied=false; d.pins_inactive_imuDrdy=0; last_burst_end=tick;
            }
            if (!ready && command==0x83) {
                check(!d.pins_inactive_actuatorEnable,"output enabled before first input");
                std::cout << "READY" << std::endl;
                ready=true; awaiting_input=true;
            }
        }
        prev_cs=cs; prev_clk=clk;
        d.eval(); context.timeInc(1);
        if (!main_before && d.status_mainLevel) {
            ++cycles;
            if (write && burst_start && got < 16) for (unsigned lane=0;lane<4;++lane) {
                if (!(mask & (1u<<lane))) continue;
                check(addr+lane==rx_base+got && ((data>>(lane*8))&255)==bytes[got],
                      "SPI RX DMA byte, order or address mismatch");
                if (++got==16) transfer_cycles=cycles-burst_start;
            }
            if (d.rvfi_valid) {
                if (benchmark) bench.instruction(d,tick,cycles,read_pc);
                check(!d.rvfi_trap,"processor trap");
                if (d.rvfi_pc_rdata==fault_pc) {
                    check(testing_stale,"controller stopped");
                    stopped=true;
                }
                if (d.rvfi_pc_rdata==read_pc) read_start=cycles;
                if (burst_start && d.rvfi_mem_wmask && d.rvfi_mem_addr==0x40030014 &&
                    d.rvfi_mem_wdata==all) {
                    check(got==16 && !published, "PWM apply without complete fresh sensor frame");
                    published=tick;
                    if (benchmark) bench.apply=cycles;
                }
            }
        }
        unsigned enabled=d.pins_inactive_actuatorEnable, value=d.pins_inactive_actuatorOut&enabled;
        if (testing_stale && enabled!=all) {
            check(!enabled && stopped, "PWM disabled before the stale fault or only partly disabled");
            if (!disabled_tick) {
                disabled_tick=tick;
                uint64_t delay=tick-last_burst_end;
                // 2 s firmware timeout, plus at most 1 ms of driver polling.
                check(delay>=2'000'000*ticks_per_us && delay<2'001'000*ticks_per_us,"stale cutoff timing");
                supplied=true; d.pins_inactive_imuDrdy=1;
            }
        }
        if (disabled_tick) {
            check(!enabled,"stale cutoff did not stay latched");
            if (tick-disabled_tick >= 5000*ticks_per_us) {
                std::cout<<"STOP "<<(disabled_tick-last_burst_end)/ticks_per_us<<std::endl;
                break;
            }
        }
        for (unsigned ch=0;ch<9;++ch) {
            unsigned bit=1u<<ch;
            // Allow one whole boundary after APPLY, including a partially
            // completed old pulse. Only complete new physical pulses count.
            if (published && tick-published > 4000*ticks_per_us && (value&bit) && !(prev_value&bit))
                rise[ch]=tick;
            if (rise[ch] && !(value&bit) && (prev_value&bit)) {
                check(enabled&bit,"PWM output lost OE before falling edge");
                uint64_t length=tick-rise[ch];
                check(length%ticks_per_us==0,"PWM duration is not a whole microsecond");
                widths[ch]=length/ticks_per_us;
                check(widths[ch]>=1000 && widths[ch]<=2000,"PWM outside [1000,2000] us");
                rise[ch]=0;
            }
        }
        if (benchmark && published) bench.pins(tick,value,prev_value);
        prev_value=value;
        if (published && widths[8]) {
            check(enabled==all,"PWM output enable incomplete");
            bool complete=true;
            for (auto w:widths) complete&=w!=0;
            if (!complete) continue;
            if (benchmark) bench.finish(seq,burst_start,transfer_cycles,widths);
            std::cout<<"PWM "<<seq++<<" "<<transfer_cycles;
            for (auto w:widths) std::cout<<" "<<w;
            std::cout<<std::endl;
            widths.fill(0); rise.fill(0); published=0; burst_start=0; awaiting_input=true;
        }
    }
    d.final();
    return 0;
} catch(const std::exception &error) {
    std::cerr<<error.what()<<"\n";
    return 1;
}
