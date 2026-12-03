#include "VFlightIoProbe.h"
#include "../soc/boot/nor.hpp"
#include <algorithm>
#include <array>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

static void require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

// Independent 8N1 peers. The byte pattern changes at every frame.
struct SerialInput {
    unsigned baud, seed, committed = 0;
    unsigned byte(unsigned n) const { return (seed + 7 * n) & 255; }
    bool pin(uint64_t elapsed) const {
        uint64_t bit = elapsed * baud / 96000000;
        unsigned pos = bit % 10;
        return pos == 9 || (pos && ((byte(bit / 10) >> (pos - 1)) & 1));
    }
    void check(unsigned offset, unsigned data) {
        require(offset == committed % 256 && data == byte(committed), "UART RX ring data/order");
        ++committed;
    }
};

// A preconfigured SPI mode-0 sensor. Bytes 0 and 1 are command and dummy.
static unsigned reply(unsigned frame, unsigned n) {
    const std::array<unsigned,16> bytes = {0,0,2,0,3,0,0,8,1,0,2,0,3,0,0x34,0x12};
    return (bytes.at(n) + (n == 14 ? frame : 0)) & 255;
}

int main(int argc, char** argv) {
    try {
        require(argc == 16, "expected flash, thirteen ELF symbols and sample count");
        std::ifstream file(argv[1], std::ios::binary);
        require(bool(file), "cannot read flash");
        Nor nor(std::vector<uint8_t>((std::istreambuf_iterator<char>(file)), {}));
        auto sym = [&](int n) { return std::stoul(argv[n], nullptr, 16); };
        const unsigned ready=sym(2), request=sym(3), ctrl=sym(4), ctrlEnd=sym(5),
            done=sym(6), fault=sym(7), imu=sym(8), radio=sym(9), gps=sym(10), top=sym(11),
            readback=sym(12), irq=sym(13), frameDone=sym(14), samples=std::stoul(argv[15]);
        VerilatedContext context;
        VFlightIoProbe d(&context);
        d.oscIn=0; d.aonClockIn=0; d.aonClockSelect=0; d.porBypass=0; d.externalReset_n=1;
        d.model_lfClock=0; d.model_porReference=0; d.model_supplyMv=0;
        d.pins_uartRx_0=1; d.pins_uartRx_1=1; d.pins_uartRx_2=1;
        d.pins_i2cSclIn=1; d.pins_i2cSdaIn=1; d.pins_aonExtraIn=0;
        d.pins_inactive_gpioIn=0; d.pins_inactive_jtagTms=1; d.pins_inactive_qspiDqIn=2;
        d.eval();
        SerialInput rc{420000,0x51}, ubx{115200,0x23};
        uint64_t cycles=0, epoch=0, begin=0, controlBegin=0, previousMain=0, edgeTick=0;
        unsigned frames=0, byteCount=0, wireBits=0, txByte=0, decoded=0, minSp=top;
        unsigned rcStart=0, gpsStart=0, txStart=0, cpuBytes=0;
        bool previousCs=true, previousSclk=false, previousTx=true;
        int txBit=-1;
        uint64_t txBegin=0;
        unsigned txValue=0, lastPc=0, readyCycle=0;
        std::vector<unsigned> transfers, controls, setup, releases, irqEntries, controlComplete;
        for (uint64_t tick=1; tick<=300000000; ++tick) {
            bool mainBefore=d.status_mainLevel, write=d.dmaWrite;
            unsigned address=d.dmaAddress, mask=d.dmaMask, data=d.dmaData;
            if (tick == 15001) d.model_supplyMv=3300;
            if (epoch) {
                d.pins_uartRx_1=rc.pin(tick-epoch);
                d.pins_uartRx_2=ubx.pin(tick-epoch);
            }
            d.oscIn=d.oscEn ? !d.oscIn : 0;
            if (!(tick%1500)) d.model_lfClock=!d.model_lfClock;
            if (!(tick%48)) d.model_porReference=!d.model_porReference;
            d.eval();
            d.pins_inactive_qspiDqIn=nor.update(d.pins_inactive_qspiCs_n&1,
                d.pins_inactive_qspiSclk,d.pins_inactive_qspiDqOut,d.pins_inactive_qspiDqEnable);
            bool cs=d.pins_spiCs_n & 1, sclk=d.pins_spiSclk;
            if (!cs && previousCs) {
                require(begin, "SPI select before request");
                wireBits=0; txByte=0; edgeTick=0;
                setup.push_back(cycles+1-begin);
            }
            if (!cs && !previousSclk && sclk) {
                require(wireBits < 128 && frames, "unexpected SPI clock");
                if (edgeTick) require(tick-edgeTick == 72, "SPI period differs from 1.333 MHz");
                edgeTick=tick;
                txByte=((txByte<<1) | d.pins_spiMosi) & 255;
                if (++wireBits % 8 == 0)
                    require(txByte == (wireBits==8 ? 0x8c : 0), "SPI burst request bytes");
            }
            if (!cs && (!sclk || previousCs) && wireBits<128)
                d.pins_spiMiso=(reply(frames-1,wireBits/8) >> (7-wireBits%8)) & 1;
            if (cs && !previousCs) require(wireBits==128, "short SPI transfer");
            previousCs=cs; previousSclk=sclk;
            d.eval(); context.timeInc(1);

            bool tx=d.pins_uartTx_0;
            if (epoch && txBit<0 && previousTx && !tx) { txBit=0; txBegin=tick; txValue=0; }
            if (txBit>=0 && tick-txBegin == (uint64_t(3+2*txBit)*96000000)/(2*921600)) {
                if (txBit==8) {
                    require(tx && txValue==((decoded/64+3*(decoded%64)) & 255), "recorder wire data/framing");
                    ++decoded; txBit=-1;
                } else txValue |= unsigned(tx) << txBit++;
            }
            previousTx=tx;
            if (mainBefore || !d.status_mainLevel) continue;
            ++cycles;
            if (epoch && previousMain) require(tick-previousMain==12, "main clock differs from 8 MHz");
            previousMain=tick;
            if (write && epoch) for (unsigned i=0; i<4; ++i) {
                if (!(mask & (1u<<i))) continue;
                unsigned at=address+i, value=(data>>(8*i))&255;
                if (at>=radio && at<radio+256) rc.check(at-radio,value);
                if (at>=gps && at<gps+256) ubx.check(at-gps,value);
                if (at<imu || at>=imu+16) continue;
                require(begin && at==imu+byteCount && value==reply(frames-1,byteCount),"SPI DMA SRAM data/order");
                if (++byteCount==16) {
                    require(rc.committed>rcStart && ubx.committed>gpsStart && decoded>txStart,
                            "missing concurrent UART RX/TX during burst");
                    transfers.push_back(cycles-begin);
                    std::cout<<"burst "<<frames<<" cycles="<<transfers.back()<<std::endl;
                    begin=0;
                }
            }
            if (!d.rvfi_valid) continue;
            unsigned pc=d.rvfi_pc_rdata;
            lastPc=pc;
            require(!d.rvfi_trap && pc!=fault, "core trap/fixture fault at "+std::to_string(pc));
            if (epoch && pc>=0x20000000 && pc<0x20003800 && d.rvfi_rd_addr==2) {
                minSp=std::min(minSp,unsigned(d.rvfi_rd_wdata));
                require(minSp>=top-1152 && d.rvfi_rd_wdata<=top, "reserved stack exceeded");
            }
            if (pc==ready) { epoch=tick; readyCycle=cycles; }
            if (pc==irq) irqEntries.push_back(cycles);
            if (pc==request) {
                require(!begin && frames<samples, "overlapping or excess requests");
                require(cpuBytes==frames*16, "previous SRAM buffer not consumed");
                begin=cycles; byteCount=0; ++frames;
                releases.push_back(cycles);
                rcStart=rc.committed; gpsStart=ubx.committed; txStart=decoded;
            }
            if (pc==ctrl) controlBegin=cycles;
            if (pc==ctrlEnd) {
                require(controlBegin!=0,"control start");
                controls.push_back(cycles-controlBegin); controlBegin=0;
            }
            if (pc==frameDone) controlComplete.push_back(cycles);
            if (pc==readback) {
                unsigned index=cpuBytes%16;
                require(frames && d.rvfi_mem_addr==imu+index && d.rvfi_rd_wdata==reply(frames-1,index),
                        "CPU readback from IMU buffer");
                ++cpuBytes;
            }
            if (pc!=done) continue;
            require(transfers.size()==samples && irqEntries.size()==2*samples && controls.size()==6 &&
                    decoded==64*samples && cpuBytes==16*samples &&
                    minSp<=top && top-minSp<=1152,
                    "incomplete run or stack exceeded");
            require(controlComplete.size()==6, "missing foreground completion");
            unsigned misses=0;
            for (unsigned i=0;i<6;++i) {
                // Ready is just before the timer enable, a conservative epoch.
                unsigned deadline=readyCycle+8000+(i+1)*8000*(samples/6);
                if (controlComplete[i]>=deadline) ++misses;
            }
            auto list=[](const std::vector<unsigned>& v) {
                for (unsigned i=0;i<v.size();++i) std::cout<<(i?",":"")<<v[i];
            };
            std::cout<<"{\"spi_cycles\":["; list(transfers);
            std::cout<<"],\"control_cycles\":["; list(controls);
            std::cout<<"],\"request_cycles\":["; list(releases);
            std::cout<<"],\"request_to_cs_cycles\":["; list(setup);
            std::cout<<"],\"irq_entry_cycles\":["; list(irqEntries);
            std::cout<<"],\"control_complete_cycles\":["; list(controlComplete);
            std::cout<<"],\"control_deadline_misses\":"<<misses<<",\"rc_bytes\":"<<rc.committed<<",\"gps_bytes\":"<<ubx.committed
                     <<",\"recorder_wire_bytes\":"<<decoded<<",\"observed_stack_bytes\":"<<top-minSp<<"}\n";
            return 0;
        }
        throw std::runtime_error("timeout last PC="+std::to_string(lastPc)+" frames="+std::to_string(frames));
    } catch (const std::exception& e) {
        std::cerr<<e.what()<<"\n";
        return 1;
    }
}
