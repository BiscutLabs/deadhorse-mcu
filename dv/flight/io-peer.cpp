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

#include "io-bmi-peer.hpp"

static bool isLoad(unsigned insn) {
    if ((insn & 3) == 3) return (insn & 127) == 3 || (insn & 127) == 7;
    const unsigned quadrant = insn & 3, function = (insn >> 13) & 7;
    return (quadrant == 0 || quadrant == 2) && function >= 1 && function <= 3;
}

// Independent 8N1 peers. The byte pattern changes at every frame.
struct SerialInput {
    unsigned baud, seed, committed = 0, consumed = 0, peakUnread = 0;
    unsigned byte(unsigned n) const { return (seed + 7 * n) & 255; }
    bool pin(uint64_t elapsed) const {
        uint64_t bit = elapsed * baud / 96000000;
        unsigned pos = bit % 10;
        return pos == 9 || (pos && ((byte(bit / 10) >> (pos - 1)) & 1));
    }
    void check(unsigned offset, unsigned data) {
        require(offset == committed % 256 && data == byte(committed), "UART RX ring data/order");
        ++committed;
        peakUnread = std::max(peakUnread, committed - consumed);
        require(peakUnread < 256, "UART RX unread ring reached capacity");
    }
    void consume(unsigned offset, unsigned value) {
        if (consumed >= committed || offset != consumed % 256 || value != byte(consumed)) {
            std::cerr<<"baud="<<baud<<" read="<<consumed<<" produced="<<committed
                     <<" offset="<<offset<<" value="<<value<<" expected="<<byte(consumed)<<"\n";
            throw std::runtime_error("UART RX CPU read data/order");
        }
        ++consumed;
    }
};

// A preconfigured SPI mode-0 sensor. Bytes 0 and 1 are command and dummy.
static unsigned reply(unsigned frame, unsigned n) {
    const std::array<unsigned,16> bytes = {0,0,2,0,3,0,0,8,1,0,2,0,3,0,0x34,0x12};
    return (bytes.at(n) + (n == 14 ? frame : 0)) & 255;
}

int main(int argc, char** argv) {
    try {
        std::vector<uint8_t> expectedApp;
        if (argc > 2 && std::string(argv[argc-2]) == "--expect-app") {
            std::ifstream program(argv[argc-1], std::ios::binary);
            expectedApp.assign(std::istreambuf_iterator<char>(program), {});
            require(!expectedApp.empty() && expectedApp.size() <= 14336, "invalid expected application");
            argc -= 2;
        }
        require((argc >= 16 && argc <= 19) || argc==21, "expected flash, symbols, reads, optional control count and watcher slot or --sensor FILE [slow-begin slow-end]");
        std::ifstream file(argv[1], std::ios::binary);
        require(bool(file), "cannot read flash");
        Nor nor(std::vector<uint8_t>((std::istreambuf_iterator<char>(file)), {}));
        auto sym = [&](int n) { return std::stoul(argv[n], nullptr, 16); };
        const unsigned ready=sym(2), request=sym(3), ctrl=sym(4), ctrlEnd=sym(5),
            done=sym(6), fault=sym(7), imu=sym(8), radio=sym(9), gps=sym(10), top=sym(11),
            readback=sym(12), irq=sym(13), frameDone=sym(14), samples=std::stoul(argv[15]);
        const unsigned controlFrames = argc >= 17 ? std::stoul(argv[16]) : 6;
        const bool paired = argc == 18;
        const bool integrated = argc >= 19;
        const bool slow = argc==21;
        const unsigned slowBegin=slow ? sym(19) : 0, slowEnd=slow ? sym(20) : 0;
        StartupSensor sensor;
        if (integrated) {
            const std::string mode=argv[17];
            require(mode=="--sensor" || mode=="--sensor-init-error", "expected sensor mode and file");
            sensor.load(argv[18]);
            sensor.rejectInit=(mode=="--sensor-init-error");
        }
        const unsigned slot = paired ? std::stoul(argv[17]) : 0;
        require(slot < 3, "invalid expected boot slot");
        require(controlFrames > 0 && (samples == controlFrames || samples == 2*controlFrames),
                "unexpected I/O to control ratio");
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
        unsigned armedInstructions=0, matchedInstructions=0;
        bool appStack=false;
        unsigned rcStart=0, gpsStart=0, txStart=0, cpuBytes=0;
        bool previousCs=true, previousSclk=false, previousTx=true;
        int txBit=-1;
        uint64_t txBegin=0;
        unsigned txValue=0, lastPc=0, readyCycle=0;
        std::array<unsigned, 8> recentPc{};
        unsigned retired=0;
        std::vector<unsigned> transfers, controls, setup, releases, irqEntries, controlComplete;
        std::vector<unsigned> irqReturns;
        std::vector<unsigned> slowStarts, slowEnds;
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
            if (epoch) require(d.pins_inactive_qspiCs_n&1, "armed CS0 flash selection");
            bool cs=d.pins_spiCs_n & 1, sclk=d.pins_spiSclk;
            bool startup=integrated && !epoch;
            if (!cs && previousCs) {
                require(startup || begin, "SPI select before request");
                wireBits=0; txByte=0; edgeTick=0;
                if (startup) sensor.frame.clear();
                else setup.push_back(cycles+1-begin);
            }
            if (!cs && !previousSclk && sclk) {
                require(wireBits < 128 && (startup || frames), "unexpected SPI clock");
                if (edgeTick) require(tick-edgeTick == 72, "SPI period differs from 1.333 MHz");
                edgeTick=tick;
                txByte=((txByte<<1) | d.pins_spiMosi) & 255;
                if (++wireBits % 8 == 0) {
                    if (startup) sensor.frame.push_back(txByte);
                    else require(txByte == (wireBits==8 ? 0x8c : 0), "SPI burst request bytes");
                }
            }
            if (!cs && (!sclk || previousCs) && wireBits<128) {
                unsigned value=startup ? sensor.response(wireBits/8,cycles) : reply(frames-1,wireBits/8);
                d.pins_spiMiso=(value >> (7-wireBits%8)) & 1;
            }
            if (cs && !previousCs) {
                if (startup) {
                    require(wireBits%8==0, "partial startup SPI byte");
                    sensor.finish(cycles);
                } else require(wireBits==128, "short SPI transfer");
            }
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
            if (!expectedApp.empty() && pc>=0x20000000 && pc<0x20003800) {
                const unsigned offset=pc-0x20000000;
                const unsigned size=(d.rvfi_insn & 3)==3 ? 4 : 2;
                require(offset+size<=expectedApp.size(), "instruction outside expected binary");
                for (unsigned i=0; i<size; ++i) {
                    if (expectedApp[offset+i] != ((d.rvfi_insn >> (8*i)) & 255))
                        throw std::runtime_error("retired instruction differs from expected binary at "+std::to_string(pc));
                }
                ++matchedInstructions;
            }
            if (d.rvfi_trap || pc==fault) {
                std::cerr<<"preceding PCs:";
                for (unsigned i=0; i<recentPc.size(); ++i)
                    std::cerr<<" "<<std::hex<<recentPc[(retired+i)%recentPc.size()];
                std::cerr<<std::dec<<" reads="<<frames<<" control completions="<<controlComplete.size()
                         <<" rc unread="<<rc.committed-rc.consumed
                         <<" gps unread="<<ubx.committed-ubx.consumed
                         <<" startup_bytes="<<sensor.uploaded<<" init_status="<<sensor.statusRead
                         <<" epochs="<<bool(epoch)<<"\n";
            }
            recentPc[retired++ % recentPc.size()]=pc;
            lastPc=pc;
            require(!d.rvfi_trap && pc!=fault, "core trap/fixture fault at "+std::to_string(pc));
            if (epoch) {
                require(pc>=0x20000000 && pc<0x20003800, "armed instruction outside application SRAM");
                // RVFI reports the LSU width even for non-memory instructions.
                if (isLoad(d.rvfi_insn)) require((d.rvfi_mem_addr>>28)!=1, "armed data read from XIP");
                ++armedInstructions;
            }
            // Volatile uint8_t loads retire as LBU on the production RV32IMFC core.
            if (epoch && (d.rvfi_insn & 0x707f) == 0x4003 && d.rvfi_mem_rmask) {
                const unsigned at=d.rvfi_mem_addr;
                if (at>=radio && at<radio+256) rc.consume(at-radio,d.rvfi_rd_wdata);
                if (at>=gps && at<gps+256) ubx.consume(at-gps,d.rvfi_rd_wdata);
            }
            if (pc>=0x20000000 && pc<0x20003800 && d.rvfi_rd_addr==2 &&
                (epoch || (integrated && (appStack || d.rvfi_rd_wdata==top)))) {
                appStack=true;
                minSp=std::min(minSp,unsigned(d.rvfi_rd_wdata));
                require(minSp>=top-1152 && d.rvfi_rd_wdata<=top, "reserved stack exceeded");
            }
            if (pc==ready) {
                require(!integrated || (sensor.ready() && appStack), "incomplete sensor startup or stack initialization");
                epoch=tick; readyCycle=cycles;
            }
            if (pc==irq) irqEntries.push_back(cycles);
            if (slow && pc==slowBegin) slowStarts.push_back(cycles);
            if (slow && pc==slowEnd) slowEnds.push_back(cycles);
            if (epoch && d.rvfi_insn==0x30200073) {
                require(irqEntries.size()==irqReturns.size()+1, "unmatched timer interrupt return");
                irqReturns.push_back(cycles+1);
            }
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
            if (pc==frameDone) {
                controlComplete.push_back(cycles);
                const uint64_t release=readyCycle+8000+(controlComplete.size()-1)*8000*(samples/controlFrames);
                std::cout<<"control "<<controlComplete.size()<<" cycles from scheduled release="
                         <<cycles-release<<" call="<<controls.back()<<std::endl;
            }
            if (pc==readback) {
                unsigned index=cpuBytes%16;
                require(frames && d.rvfi_mem_addr==imu+index && d.rvfi_rd_wdata==reply(frames-1,index),
                        "CPU readback from IMU buffer");
                ++cpuBytes;
            }
            if (pc!=done) continue;
            if (paired) {
                require((d.pins_aonExtraOut & d.pins_aonExtraEnable & 4) != 0, "watcher radio power pin inactive");
                const unsigned slotBase = 4096 + 16384*slot;
                auto word = [&](unsigned at) {
                    unsigned value=0;
                    for(unsigned i=0;i<4;++i) value|=unsigned(nor.bytes.at(at+i))<<(8*i);
                    return value;
                };
                const unsigned mainBytes=word(slotBase+16), liteBytes=word(slotBase+28);
                require(mainBytes && liteBytes && mainBytes+liteBytes+256 <= 16384, "invalid paired image length");
                const unsigned lastLiteWord=slotBase + 256 + mainBytes + liteBytes - 4;
                require(std::find(nor.readAddresses.begin(), nor.readAddresses.end(), lastLiteWord)
                        != nor.readAddresses.end(), "missing expected watcher flash read");
            }
            require(transfers.size()==samples && irqEntries.size()==2*samples && controls.size()==controlFrames &&
                    decoded==64*samples && cpuBytes==16*samples &&
                    rc.consumed && ubx.consumed && minSp<=top && top-minSp<=1152,
                    "incomplete run or stack exceeded");
            require(controlComplete.size()==controlFrames, "missing foreground completion");
            require(irqReturns.size()==irqEntries.size(), "missing timer interrupt return");
            unsigned misses=0;
            unsigned slowMin=0, slowMax=0;
            if (slow) {
                require(slowStarts.size()==controlFrames && slowEnds.size()==controlFrames, "missing modeled job release");
                slowMin=~0u;
                for (unsigned i=0;i<controlFrames;++i) {
                    unsigned elapsed=slowEnds[i]-slowStarts[i];
                    for (unsigned j=0;j<irqEntries.size();++j) {
                        const unsigned first=std::max(slowStarts[i],irqEntries[j]), last=std::min(slowEnds[i],irqReturns[j]);
                        if (last>first) elapsed-=last-first;
                    }
                    require(elapsed>=650*(samples/controlFrames), "modeled job undercharged");
                    slowMin=std::min(slowMin,elapsed); slowMax=std::max(slowMax,elapsed);
                }
            }
            unsigned maxIrq=0, maxIrqPerRelease=0;
            for(unsigned i=0;i<irqEntries.size();++i)
                maxIrq=std::max(maxIrq,irqReturns[i]-irqEntries[i]);
            for (unsigned i=0;i<controlFrames;++i) {
                // Ready is just before the timer enable, a conservative epoch.
                const unsigned period=8000*(samples/controlFrames);
                const unsigned start=readyCycle+8000+i*period, deadline=start+period;
                if (controlComplete[i]>=deadline) ++misses;
                unsigned service=0;
                for(unsigned j=0;j<irqEntries.size();++j) {
                    const unsigned first=std::max(start,irqEntries[j]), last=std::min(deadline,irqReturns[j]);
                    if(last>first) service+=last-first;
                }
                maxIrqPerRelease=std::max(maxIrqPerRelease,service);
            }
            auto list=[](const std::vector<unsigned>& v) {
                for (unsigned i=0;i<v.size();++i) std::cout<<(i?",":"")<<v[i];
            };
            std::cout<<"{\"spi_cycles\":["; list(transfers);
            std::cout<<"],\"control_cycles\":["; list(controls);
            std::cout<<"],\"request_cycles\":["; list(releases);
            std::cout<<"],\"request_to_cs_cycles\":["; list(setup);
            std::cout<<"],\"irq_entry_cycles\":["; list(irqEntries);
            std::cout<<"],\"irq_return_exclusive_cycles\":["; list(irqReturns);
            std::cout<<"],\"control_complete_cycles\":["; list(controlComplete);
            std::cout<<"],\"control_deadline_misses\":"<<misses<<",\"rc_bytes\":"<<rc.committed<<",\"gps_bytes\":"<<ubx.committed
                     <<",\"first_control_release_cycle\":"<<readyCycle+8000
                     <<",\"control_period_cycles\":"<<8000*(samples/controlFrames)
                     <<",\"rc_consumed\":"<<rc.consumed<<",\"gps_consumed\":"<<ubx.consumed
                     <<",\"rc_peak_unread\":"<<rc.peakUnread<<",\"gps_peak_unread\":"<<ubx.peakUnread
                     <<",\"recorder_wire_bytes\":"<<decoded<<",\"observed_stack_bytes\":"<<top-minSp
                     <<",\"max_irq_body_cycles\":"<<maxIrq<<",\"max_irq_body_cycles_per_release\":"<<maxIrqPerRelease
                     <<",\"slow_job_min_cycles\":"<<slowMin<<",\"slow_job_max_cycles\":"<<slowMax
                     <<",\"matched_application_instructions\":"<<matchedInstructions
                     <<",\"armed_instructions_checked\":"<<armedInstructions<<"}\n";
            return 0;
        }
        throw std::runtime_error("timeout last PC="+std::to_string(lastPc)+" frames="+std::to_string(frames));
    } catch (const std::exception& e) {
        std::cerr<<e.what()<<"\n";
        return 1;
    }
}
