/* Cold-boot the *board* binary and check the same serial contract used on J13. */
#include "VFlightIoProbe.h"
#include "../../soc/boot/nor.hpp"
#include <fstream>
#include <iostream>
#include <iterator>
#include <string>

int main(int argc,char** argv) {
    if(argc<5 || argc>7) return 2;
    const unsigned reads=argc>=6 ? std::stoul(argv[5]) : 6;
    const bool rxFault=argc==7 && std::string(argv[6])=="unified-rx-fault";
    const bool unified=rxFault || (argc==7 && std::string(argv[6])=="unified");
    const bool stream=unified || (argc==7 && std::string(argv[6])=="stream");
    const bool xip=argc==7 && std::string(argv[6])=="xip";
    if((argc==7 && !stream && !xip) || (!stream && reads!=6 && reads!=12)) return 2;
    if(!reads || reads>1024) return 2;
    const unsigned expectedBytes=xip ? 32 : 64*reads + (unified ? 72 : stream ? 40 : 4*(14+reads));
    std::ifstream file(argv[1],std::ios::binary);
    Nor nor(std::vector<uint8_t>((std::istreambuf_iterator<char>(file)),{}));
    if(nor.bytes.size()!=65536) return 2;
    const unsigned waitPc=std::stoul(argv[2],nullptr,16), fault=std::stoul(argv[3],nullptr,16);
    VFlightIoProbe d;
    d.oscIn=0; d.aonClockIn=0; d.aonClockSelect=0; d.porBypass=0; d.externalReset_n=1;
    d.model_lfClock=0; d.model_porReference=0; d.model_supplyMv=0;
    d.pins_uartRx_0=1; d.pins_uartRx_1=1; d.pins_uartRx_2=1;
    d.pins_i2cSclIn=1; d.pins_i2cSdaIn=1; d.pins_aonExtraIn=0;
    d.pins_inactive_gpioIn=0; d.pins_inactive_jtagTms=1; d.pins_inactive_qspiDqIn=2;
    d.pins_spiMiso=0; d.eval();
    uint64_t start=0, txStart=0, previousMain=0;
    bool previousTx=true;
    int txBit=-1;
    unsigned cs1Clocks=0, cs1Frames=0, coldInstructions=0;
    bool previousCs1=true, previousClock=false;
    unsigned upperInstructions=0, rxWrites=0, spiBits=0, spiFrames=0;
    bool previousSpi=false, previousSelect=false;
    auto spiByte=[](unsigned index) { return (0xa9u + 37u*index) & 255; };
    unsigned txByte=0, pc=0;
    std::vector<unsigned char> received;
    const unsigned char command[]={'G',0x01,0x82,0x43,0xbc};
    // Unified ABI3 loads and hashes a >16 KiB immutable image before the UART challenge.
    const uint64_t bootTicks=unified ? 192000000ULL : 65000000ULL;
    for(uint64_t tick=1;tick<bootTicks+96000ULL*reads;++tick) {
        if(tick==15001)d.model_supplyMv=3300;
        if(start && tick>=start) {
            unsigned bit=(tick-start)*921600/96000000, pos=bit%10;
            d.pins_uartRx_0 = bit>=50 || pos==9 || (pos && ((command[bit/10]>>(pos-1))&1));
        }
        bool main=d.status_mainLevel, dmaWrite=d.dmaWrite;
        unsigned dmaAddress=d.dmaAddress, dmaMask=d.dmaMask, dmaData=d.dmaData;
        d.oscIn=d.oscEn?!d.oscIn:0;
        if(!(tick%1500))d.model_lfClock=!d.model_lfClock;
        if(!(tick%48))d.model_porReference=!d.model_porReference;
        d.eval();
        d.pins_inactive_qspiDqIn=nor.update(d.pins_inactive_qspiCs_n&1,d.pins_inactive_qspiSclk,
                                            d.pins_inactive_qspiDqOut,d.pins_inactive_qspiDqEnable);
        if(unified) {
            bool selected=!(d.pins_spiCs_n&1), clk=d.pins_spiSclk;
            if(!selected && previousSelect) ++spiFrames;
            if(!selected) spiBits=0;
            else if(!previousSpi && clk) ++spiBits;
            if(selected && !clk && spiBits<128) {
                unsigned value=spiByte(spiBits/8);
                if(rxFault && spiFrames==1 && spiBits/8==12) value^=1;
                d.pins_spiMiso=(value>>(7-spiBits%8))&1;
            }
            previousSpi=clk;
            previousSelect=selected;
        }
        d.eval(); Verilated::timeInc(1);
        if(unified && !main && d.status_mainLevel && dmaWrite) {
            for(unsigned lane=0;lane<4;++lane) {
                unsigned at=dmaAddress+lane;
                if(!(dmaMask&(1u<<lane)) || at<0x20007010 || at>=0x20007020) continue;
                unsigned value=spiByte(rxWrites%16);
                if(rxFault && rxWrites==12) value^=1;
                if(at!=0x20007010+rxWrites%16 || ((dmaData>>(8*lane))&255)!=value) {
                    std::cerr<<"upper SRAM SPI DMA data/order at "<<std::hex<<at<<"\n";
                    return 1;
                }
                ++rxWrites;
            }
        }
        if(xip) {
            bool cs1=d.pins_inactive_qspiCs_n & 2, clock=d.pins_inactive_qspiSclk;
            if(!cs1 && !previousClock && clock) ++cs1Clocks;
            if(cs1 && !previousCs1) {
                if(cs1Clocks!=103) { std::cerr<<"unexpected CS1 clocks "<<cs1Clocks<<"\n"; return 1; }
                ++cs1Frames;
                cs1Clocks=0;
            }
            previousClock=clock;
            previousCs1=cs1;
        }
        if((xip || unified) && start && !main && d.status_mainLevel) {
            if(previousMain && tick-previousMain!=12) return 1;
            previousMain=tick;
        }
        if(!main && d.status_mainLevel && d.rvfi_valid) {
            pc=d.rvfi_pc_rdata;
            if(unified && pc>=0x20004008 && pc<0x20004018) {
                if(pc!=0x20004008+4*upperInstructions) return 1;
                ++upperInstructions;
            }
            if(xip && pc>=0x1000e000 && pc<0x1000e00c) {
                if(pc!=0x1000e000 + 4*(coldInstructions%3)) return 1;
                ++coldInstructions;
            }
            if(pc==fault || d.rvfi_trap) {
                std::cerr<<"fault at "<<std::hex<<pc<<" bytes="<<std::dec<<received.size()<<"\n";
                if(rxFault && pc==fault && !d.rvfi_trap && upperInstructions==4 &&
                   spiFrames==2 && rxWrites==16)
                    std::cerr<<"firmware rejected completed altered DMA transfer\n";
                return 1;
            }
            if(!start && pc==waitPc)start=tick+9600;
        }
        bool tx=d.pins_uartTx_0;
        if(start && txBit<0 && previousTx && !tx) { txStart=tick; txBit=0;txByte=0; }
        if(txBit>=0 && tick-txStart==(uint64_t(3+2*txBit)*96000000)/(2*921600)) {
            if(txBit==8) {
                if(!tx)return 1;
                received.push_back(txByte);txBit=-1;
            } else txByte|=unsigned(tx)<<txBit++;
        }
        previousTx=tx;
        if(received.size()==expectedBytes) {
            if(unified && (upperInstructions!=4 || rxWrites!=16*(reads+1))) {
                std::cerr<<"upper retirements="<<upperInstructions<<" DMA bytes="<<rxWrites<<"\n";
                return 1;
            }
            if(xip && (cs1Frames!=2 || coldInstructions!=6)) {
                std::cerr<<"CS1 frames="<<cs1Frames<<" retired cold instructions="<<coldInstructions<<"\n";
                return 1;
            }
            std::ofstream out(argv[4],std::ios::binary);
            out.write(reinterpret_cast<const char*>(received.data()),received.size());
            std::cout<<"board application sent "<<received.size()<<" bytes\n";
            if(unified)
                std::cout<<"upper instruction retirements="<<upperInstructions
                         <<" checked upper DMA bytes="<<rxWrites
                         <<" SPI transactions="<<spiFrames<<"\n";
            return out?0:2;
        }
    }
    std::cerr<<"timeout PC="<<std::hex<<pc<<" received="<<std::dec<<received.size()<<"\n";
    return 1;
}
