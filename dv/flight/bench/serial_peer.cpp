/* Cold-boot the *board* binary and check the same serial contract used on J13. */
#include "VFlightIoProbe.h"
#include "../../soc/boot/nor.hpp"
#include <fstream>
#include <iostream>
#include <iterator>
#include <string>

int main(int argc,char** argv) {
    if(argc!=5) return 2;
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
    uint64_t start=0, txStart=0;
    bool previousTx=true;
    int txBit=-1;
    unsigned txByte=0, pc=0;
    std::vector<unsigned char> received;
    const unsigned char command[]={'G',0x01,0x82,0x43,0xbc};
    for(uint64_t tick=1;tick<65000000;++tick) {
        if(tick==15001)d.model_supplyMv=3300;
        if(start && tick>=start) {
            unsigned bit=(tick-start)*921600/96000000, pos=bit%10;
            d.pins_uartRx_0 = bit>=50 || pos==9 || (pos && ((command[bit/10]>>(pos-1))&1));
        }
        bool main=d.status_mainLevel;
        d.oscIn=d.oscEn?!d.oscIn:0;
        if(!(tick%1500))d.model_lfClock=!d.model_lfClock;
        if(!(tick%48))d.model_porReference=!d.model_porReference;
        d.eval();
        d.pins_inactive_qspiDqIn=nor.update(d.pins_inactive_qspiCs_n&1,d.pins_inactive_qspiSclk,
                                            d.pins_inactive_qspiDqOut,d.pins_inactive_qspiDqEnable);
        d.eval(); Verilated::timeInc(1);
        if(!main && d.status_mainLevel && d.rvfi_valid) {
            pc=d.rvfi_pc_rdata;
            if(pc==fault || d.rvfi_trap) {
                std::cerr<<"fault at "<<std::hex<<pc<<" bytes="<<std::dec<<received.size()<<"\n";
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
        if(received.size()==464) {
            std::ofstream out(argv[4],std::ios::binary);
            out.write(reinterpret_cast<const char*>(received.data()),received.size());
            std::cout<<"board application sent "<<received.size()<<" bytes\n";
            return out?0:2;
        }
    }
    std::cerr<<"timeout PC="<<std::hex<<pc<<" received="<<std::dec<<received.size()<<"\n";
    return 1;
}
