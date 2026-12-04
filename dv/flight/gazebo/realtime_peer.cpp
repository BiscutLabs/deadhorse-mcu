// External fixture for the production SoC. The only driven inputs are clocks,
// supply, boot flash, sensor SPI MISO and receiver UART1 RX.
#include "VFlightIoProbe.h"
#include "../../soc/boot/nor.hpp"
#include <array>
#include <algorithm>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <iterator>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

static void check(bool ok,const char *s) {if (!ok) throw std::runtime_error(s);}
constexpr uint64_t ticks_us=96;
using Channels=std::array<uint16_t,16>;
#ifdef VTOL_TIMING
#include "vtol_timing.hh"
constexpr bool vtol_timing=true;
#else
constexpr bool vtol_timing=false;
#endif

static uint8_t crc(const std::vector<uint8_t> &v) {
    unsigned c=0;
    for (size_t i=2;i<v.size();++i) {
        c^=v[i];
        for (unsigned b=0;b<8;++b) c=((c<<1)^((c&128)?0xd5:0))&255;
    }
    return c;
}
struct WireEvent {uint64_t tick;std::vector<uint8_t> bytes;};
struct Receiver {
    std::vector<WireEvent> events;
    std::vector<uint8_t> all;
    size_t cursor=0;
    void add(unsigned ms,const std::vector<uint8_t> &packet) {
        events.push_back({ms*1000*ticks_us,packet});
        all.insert(all.end(),packet.begin(),packet.end());
    }
    void command(unsigned ms,unsigned roll,unsigned pitch,unsigned throttle,unsigned yaw,
                 bool high, bool corrupt=false) {
        Channels ch; ch.fill(992);ch[0]=roll;ch[1]=pitch;ch[2]=throttle;ch[3]=yaw;ch[4]=high?1811:172;
#ifdef VTOL_TIMING
        vtol_channels(ch,ms);
#endif
        std::vector<uint8_t> bytes{0xc8,24,0x16};bytes.resize(25);
        for (unsigned i=0;i<16;++i) for(unsigned b=0;b<11;++b) {
            unsigned bit=11*i+b;
            if (ch[i]&(1<<b)) bytes[3+bit/8]|=1<<(bit%8);
        }
        bytes.push_back(crc(bytes)^corrupt);add(ms,bytes);
    }
    Receiver() {
#ifdef VTOL_TIMING
        vtol_script(*this); return;
#endif
        command(2,992,992,172,992,true);   // cold high switch must stay off
        command(12,992,992,172,992,false);
        command(22,992,992,172,992,true,true); // bad CRC must stay off
        command(32,992,992,172,992,true);
        command(42,992,992,992,992,true);
        command(52,1600,992,992,992,true);
        command(62,992,1600,992,992,true);
        command(72,992,992,992,1600,true);
        command(82,992,992,1250,992,true);
        command(92,992,992,172,992,false);
        command(102,992,992,1250,992,true); // throttle interlock
        command(112,992,992,172,992,false);
        command(122,992,992,172,992,true);
        command(132,992,992,992,992,true);
        command(142,992,992,992,992,true); // subsequently lose IMU
        command(162,992,992,172,992,true);
        command(172,992,992,172,992,false);
        command(182,992,992,172,992,true);
        command(192,992,992,992,992,true);
        command(202,992,992,992,992,true); // subsequent RC silence
        command(312,992,992,172,992,true);
        command(322,992,992,172,992,false);
        command(332,992,992,172,992,true);
        std::vector<uint8_t> lost{0xc8,12,0x14,100,100,0,0,0,0,0,0,0,0};
        lost.push_back(crc(lost));add(342,lost);
        command(352,992,992,172,992,false);
        command(362,992,992,172,992,true);
        /* Back-to-back valid 0x16 frames, no idle gap beyond one stop bit. */
        for (unsigned i=0;i<40;++i) {
            command(372,992,992,992,992,true);
            events.back().tick+=i*((26ULL*10*96000000+419999)/420000);
        }
        command(402,992,992,172,992,false);
    }
    bool pin(uint64_t t) {
        while (cursor+1<events.size() && t>=events[cursor+1].tick) ++cursor;
        const auto &e=events[cursor];
        if(t<e.tick)return true;
        uint64_t n=(t-e.tick)*420000/96000000;
        if (n>=e.bytes.size()*10) return true;
        unsigned k=n%10;
        return k==9 || (k && ((e.bytes[n/10]>>(k-1))&1));
    }
};

struct Beat {unsigned offset,byte;bool data;};
int main(int argc,char **argv) try {
    check(argc==5,"usage: rt-peer flash symbols pulse.csv measurements.csv");
    std::ifstream rom(argv[1],std::ios::binary), names(argv[2]);std::ofstream pulses(argv[3]),metrics(argv[4]);
    Nor nor(std::vector<uint8_t>((std::istreambuf_iterator<char>(rom)),{}));
    check(nor.bytes.size()==65536 && bool(names) && bool(pulses) && bool(metrics),"inputs");
    std::map<std::string,unsigned> sym;
    for(std::string line;std::getline(names,line);) {
        unsigned pc;std::string kind,name;std::istringstream s(line);
        if(s>>std::hex>>pc>>kind>>name) sym[name]=pc;
    }
    auto read_pc=sym.at("read_registers"),stop_pc=sym.at("hil_stop"),irq_pc=sym.at("rt_timer_irq"),
         rx_base=sym.at("received"),radio_base=sym.at("radio_bytes"),sp_top=sym.at("__stack_top");
    uint32_t min_sp=sp_top;
    VerilatedContext ctx; VFlightIoProbe d(&ctx);
    d.oscIn=0;d.aonClockIn=0;d.aonClockSelect=0;d.porBypass=0;d.externalReset_n=1;
    d.model_lfClock=0;d.model_porReference=0;d.model_supplyMv=0;
    d.pins_uartRx_0=1;d.pins_uartRx_1=1;d.pins_uartRx_2=1;d.pins_i2cSclIn=1;d.pins_i2cSdaIn=1;
    d.pins_aonExtraIn=0;d.pins_inactive_gpioIn=0;d.pins_inactive_jtagTms=1;d.pins_inactive_qspiDqIn=2;
    d.pins_spiMiso=0;d.pins_inactive_imuDrdy=0;d.eval();
    uint64_t epoch=0,cycles=0,read_begin=0,data_begin=0,last_sclk=0,last_irq=0,last_dma=0;
    bool prev_cs=true,prev_clk=false,pending=false,latch=false,stack_init=false;
    unsigned bits=0,mosi=0,cmd=0,miso=0,count=0,serial_bytes=0,bursts=0,irq_count=0,prev_levels=0,prev_oe=0;
    unsigned irq_cycles=0,irq_body_max=0,service_max=0,spi_max=0,misses=0,bad_crc=0,peak_rx=0,updates=0;
    unsigned min_irq=UINT32_MAX,max_irq=0,armed_irqs=0,armed_publishes=0,late_samples=0;
    bool publication_due=false;
    std::array<uint8_t,16> payload{};
    std::array<uint64_t,9> rise{};
    std::deque<Beat> dma;
    Receiver rc;
    pulses<<"time_us,ch,width_us\n";metrics<<"time_us,kind,value\n";
    for(uint64_t tick=1;tick<(vtol_timing?480'000'000:170'000'000);++tick) {
        uint64_t rel=epoch?tick-epoch:0;
        unsigned us=rel/ticks_us;
        if(epoch) {
            d.pins_uartRx_1=rc.pin(rel);
            if(rel && rel%(2000*ticks_us)==0 && (vtol_timing || !(us>=146000 && us<160000))) {
                if(pending && prev_oe)++late_samples;
                pending=true; ++count;
            }
            d.pins_inactive_imuDrdy=pending;
        }
        bool before=d.status_mainLevel,write=d.dmaWrite;
        unsigned addr=d.dmaAddress,mask=d.dmaMask,word=d.dmaData;
        if(tick==15001)d.model_supplyMv=3300;
        d.oscIn=d.oscEn?!d.oscIn:0;
        if(!(tick%1500))d.model_lfClock=!d.model_lfClock;
        if(!(tick%48))d.model_porReference=!d.model_porReference;
        d.eval();
        d.pins_inactive_qspiDqIn=nor.update(d.pins_inactive_qspiCs_n&1,d.pins_inactive_qspiSclk,
                                            d.pins_inactive_qspiDqOut,d.pins_inactive_qspiDqEnable);
        bool cs=d.pins_spiCs_n&1,clk=d.pins_spiSclk;
        if(!cs)check(d.pins_spiEnable,"SPI OE low while selected");
        if(!cs&&prev_cs) {
            bits=mosi=miso=cmd=0;last_sclk=0;latch=pending;
            payload.fill(0);payload[7]=8; // external zero-rate, +1 g accel XYZ
            if(!vtol_timing && us>=208000 && us<216000) {payload[8]=0x60;payload[9]=9;} // +2400 gyro X
            payload[14]=count&255;payload[15]=(count>>8)&255;
        }
        if(!cs&&!prev_clk&&clk) {
            if(last_sclk)check(tick-last_sclk==72,"SCLK frequency");last_sclk=tick;
            mosi=(mosi<<1)|d.pins_spiMosi;miso=(miso<<1)|d.pins_spiMiso;
            if(++bits%8==0) {
                if(bits==8) {
                    cmd=mosi;check(cmd==0x80||cmd==0x83||cmd==0x8c,"unknown SPI request");
                    if(cmd==0x8c) {check(latch,"read without fresh sample");data_begin=read_begin;}
                } else check(!mosi,"bad MOSI");
                dma.push_back({bits/8-1,miso,cmd==0x8c});mosi=miso=0;
            }
        }
        if(!cs&&(!clk||prev_cs)&&bits<128) {
            unsigned byte=bits/8;
            unsigned value=cmd==0x8c?payload[byte]:byte!=2?0:cmd==0x80?0x24:latch?0xc0:0;
            d.pins_spiMiso=(value>>(7-bits%8))&1;
        }
        if(cs&&!prev_cs) {
            check(bits==(cmd==0x8c?128u:24u),"short SPI burst");
            if(cmd==0x8c){pending=false;++bursts;}
            if(!epoch&&cmd==0x83)epoch=tick;
        }
        prev_cs=cs;prev_clk=clk;d.eval();ctx.timeInc(1);
        if(!before&&d.status_mainLevel) {
            ++cycles;
            if(write)for(unsigned lane=0;lane<4;++lane)if(mask&(1u<<lane)) {
                unsigned at=addr+lane,v=(word>>(8*lane))&255;
                if(at>=rx_base&&at<rx_base+16) {
                    check(!dma.empty(),"unexplained SPI DMA");auto beat=dma.front();dma.pop_front();
                    check(at==rx_base+beat.offset&&v==beat.byte,"SPI DMA bytes mismatch");
                    if(beat.data&&beat.offset==15){last_dma=cycles;spi_max=std::max(spi_max,unsigned(cycles-data_begin));}
                } else {
                    check(at==radio_base+serial_bytes%256 && serial_bytes<rc.all.size() && v==rc.all[serial_bytes],
                          "external UART byte/order or ring wrap mismatch");
                    ++serial_bytes;
                }
            }
            if(d.rvfi_valid) {
                unsigned pc=d.rvfi_pc_rdata;
                if (d.rvfi_trap||pc==stop_pc) {
                    std::cerr<<"fault pc="<<std::hex<<pc<<std::dec<<" us="<<us<<"\n";throw std::runtime_error("cpu fault");
                }
                if(pc==read_pc)read_begin=cycles;
                if(pc>=0x20000000 && pc<0x20007800 && d.rvfi_rd_addr==2 &&
                   (stack_init||d.rvfi_rd_wdata==sp_top)) {
                    stack_init=true;min_sp=std::min(min_sp,d.rvfi_rd_wdata);
                }
                if(pc==irq_pc) {
                    check(!publication_due,"healthy timer job did not publish before next release");
                    publication_due=(us>=36000&&us<90000)||(us>=126000&&us<144000)||
                                    (us>=186000&&us<300000)||(us>=366000&&us<400000);
                    if(vtol_timing) publication_due=us>=80000&&us<2590000;
                    if(last_irq&&prev_oe){unsigned interval=cycles-last_irq;min_irq=std::min(min_irq,interval);max_irq=std::max(max_irq,interval);}
                    last_irq=cycles;irq_cycles=cycles;++irq_count;++armed_irqs;
                }
                if(irq_cycles&&d.rvfi_insn==0x30200073) {irq_body_max=std::max(irq_body_max,unsigned(cycles-irq_cycles+1));irq_cycles=0;}
                if(d.rvfi_mem_wmask) {
                    unsigned a=d.rvfi_mem_addr,v=d.rvfi_mem_wdata;
                    if(a==sym["rt_misses"])misses=v;
                    if(a==sym["rt_bad_crc"])bad_crc=v;
                    if(a==sym["rt_peak_rx"])peak_rx=v;
                    if(a==sym["rt_updates"])updates=v;
                    if(a==0x40030014&&v==511&&prev_oe) {
                        check(last_irq&&last_dma>last_irq && cycles-last_irq<16000,"publication without timely fresh DMA");
                        service_max=std::max(service_max,unsigned(cycles-last_irq));++armed_publishes;
                        if(vtol_timing) metrics<<us<<",publish_cycles,"<<(cycles-last_irq)<<"\n";
                        publication_due=false;
                    }
                }
            }
        }
        unsigned oe=d.pins_inactive_actuatorEnable,levels=d.pins_inactive_actuatorOut&oe;
        if(oe!=prev_oe) {
            check(oe==0||oe==511,"partial pin enable");
            metrics<<us<<",oe,"<<oe<<"\n";
            if(!oe){last_irq=0;publication_due=false;}
        }
        for(unsigned c=0;c<9;++c) {
            unsigned b=1u<<c;
            if((oe&b)&&(levels&b)&&!(prev_levels&b))rise[c]=tick;
            if((oe&b)&&!(levels&b)&&(prev_levels&b)&&rise[c]) {
                auto dt=tick-rise[c];check(dt%ticks_us==0&&dt>=1000*ticks_us&&dt<=2000*ticks_us,"PWM width");
                pulses<<us<<","<<c<<","<<dt/ticks_us<<"\n";rise[c]=0;
            }
            if(!(oe&b))rise[c]=0;
        }
        prev_oe=oe;prev_levels=levels;
        if(epoch&&us>=(vtol_timing?2710000u:410000u)) {
            check(serial_bytes==rc.all.size()&&bursts>100&&irq_count>65&&bad_crc==1&&peak_rx>=80,
                  "missing receiver saturation, IMU or interrupt coverage");
            check(!misses&&!late_samples&&spi_max<1200&&min_sp>=sym["__stack_bottom"],"missed release, input or stack budget");
            check(max_irq<16100 && min_irq>15900,"irregular control releases");
            std::cout<<"PASS serial_bytes="<<serial_bytes<<" imu="<<bursts<<" irqs="<<armed_irqs
                     <<" armed_publishes="<<armed_publishes<<" updates="<<updates<<" bad_crc="<<bad_crc
                     <<" ring_peak="<<peak_rx<<" stack="<<sp_top-min_sp<<" spi_cycles="<<spi_max
                     <<" irq_body_cycles="<<irq_body_max<<" irq_to_publish_cycles="<<service_max
                     <<" min_release_cycles="<<min_irq<<" max_release_cycles="<<max_irq<<" misses="<<misses<<"\n";
            d.final();return 0;
        }
    }
    throw std::runtime_error("firmware timeout");
} catch(const std::exception &e){std::cerr<<e.what()<<"\n";return 1;}
