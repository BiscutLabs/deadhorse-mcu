#include "VGazeboBench.h"
#include <array>
#include <cstdint>
#include <cstdio>
#include <stdexcept>
#include <string>
#include <vector>

static void require(bool b, const char *s) { if (!b) throw std::runtime_error(s); }

class Bench {
 public:
    VGazeboBench dut;
    uint64_t ticks = 0;
    unsigned rxState = 0, rxDelay = 0, rxShift = 0, offsetUs = 0;
    std::vector<uint8_t> received;
    bool pwm = false;
    unsigned enabled = 511;

    Bench() {
        dut.up = 0; dut.cs = 1; dut.sclk = 0; dut.mosi = 0; dut.serialIn = 1;
        edges(32); dut.up = 1; edges(128);
    }
    void edges(unsigned n) {
        for (unsigned i = 0; i < n; ++i) {
            const unsigned phase = (ticks/48) % 4000;
            unsigned pads = 0;
            for (unsigned ch=0; ch<9; ++ch) {
                if (pwm && phase >= offsetUs && phase < offsetUs + 1000 + 100*ch)
                    pads |= 1u << ch;
            }
            dut.actuator=pads; dut.disabled=(~enabled)&511;
            dut.clk=0; dut.eval();
            dut.clk=1; dut.eval();
            ++ticks;
            const bool bit = dut.serialOut;
            if (!rxState) {
                if (!bit) {rxState=1; rxDelay=77; rxShift=0;}
            } else if (rxDelay) --rxDelay;
            else if (rxState<=8) {
                rxShift |= unsigned(bit) << (rxState-1);
                ++rxState; rxDelay=51;
            } else {
                require(bit,"TX stop bit");
                received.push_back(rxShift); rxState=0;
            }
        }
    }
    void tx(uint8_t b) {
        dut.serialIn=0; edges(52);
        for (unsigned i=0; i<8; ++i) {dut.serialIn=(b>>i)&1; edges(52);}
        dut.serialIn=1; edges(52);
    }
    static uint16_t crc(const std::vector<uint8_t>& bytes, size_t at, size_t end) {
        uint16_t x=65535;
        for (;at<end;++at) for(unsigned m=128;m;m>>=1) {
            const bool differing=((x&32768)!=0) != ((bytes[at]&m)!=0);
            x<<=1;
            if(differing)x^=0x1021;
        }
        return x;
    }
    std::vector<uint8_t> command(unsigned op, unsigned seq, int base=0, bool corrupt=false) {
        std::vector<uint8_t> packet={'D','H',uint8_t(op),uint8_t(seq),uint8_t(seq>>8)};
        for(unsigned i=0;i<12;++i)packet.push_back(base+i);
        auto sum=crc(packet,2,packet.size());
        packet.push_back(sum^(corrupt?1:0)); packet.push_back(sum>>8);
        received.clear();
        for(auto b:packet)tx(b);
        edges(62000);
        if(corrupt){require(received.empty(),"accepted corrupt request");return {};}
        require(received.size()==115,"snapshot length"); require(received[0]=='D'&&received[1]=='H'&&received[2]==0x81,"snapshot sync");
        require(received[3]==uint8_t(seq)&&received[4]==uint8_t(seq>>8),"wrong request token");
        require(crc(received,2,113)==(received[113]|unsigned(received[114])<<8),"bad snapshot crc");
        return received;
    }
    std::vector<uint8_t> spi(uint8_t reg, unsigned length) {
        std::vector<uint8_t> rx;
        dut.cs=0; edges(24);
        for(unsigned i=0;i<length;++i) {
            unsigned b=i?0:reg; unsigned incoming=0;
            for(unsigned mask=128;mask;mask>>=1) {
                // Mode 0 at 4 MHz (six 48 MHz clocks per half period).
                // Sample the returned wire immediately before its rising edge.
                dut.mosi=(b&mask)!=0; edges(6);
                incoming=(incoming<<1)|dut.miso;
                dut.sclk=1; edges(6); dut.sclk=0;
            }
            rx.push_back(incoming);
        }
        dut.cs=1;edges(100);return rx;
    }
    static unsigned half(const std::vector<uint8_t>& v,unsigned i){return v[i]|(v[i+1]<<8);}
    void run(){
        auto clean=command(3,0x17ff);require(clean[5]==0&&clean[6]==0,"initial clear");
        command(1,0x219a,11,true);
        require(command(2,2)[5]==1,"CRC fault absent");
        command(3,3);
        tx('D'); tx('H'); tx(1); edges(97000);
        require(command(2,4)[5]==2,"truncated frame not flagged");
        command(3,5);
        require(spi(0x80,3)[2]==0x24,"WHOAMI");
        require(spi(0x83,3)[2]==0,"fresh without data");
        command(1,0x1234,100); command(1,0x2345,150);
        auto overflow=command(1,0x3456,200);require(overflow[5]==4&&overflow[6]==2,"overrun not rejected");
        require(dut.ready&&spi(0x83,3)[2]==0xc0,"queued status");
        spi(0x8c,5);
        auto truncated=command(2,6);require((truncated[5]&16)&&truncated[6]==2,"short SPI read was not rejected");
        for(unsigned k=0;k<2;++k){
            auto b=spi(0x8c,16);
            for(unsigned i=0;i<12;++i)require(b[2+i]==100+50*k+i,"wrong SPI data or byte order");
            auto s=command(2,7+k);
            require(half(s,7)==(k?0x2345:0x1234)&&s[6]==1-k,"wrong consumption order");
            for(unsigned i=0;i<12;++i)require(s[25+i]==b[2+i],"wire evidence mismatch");
        }
        require(!dut.ready&&spi(0x83,3)[2]==0,"empty status after consume");
        pwm=true; edges(48*14000);
        auto data=command(2,9);
        require(half(data,37)==511&&half(data,39)==511,"PWM valid mask");
        bool swappedCaught=false;
        for(unsigned ch=0;ch<9;++ch){
            const auto at=41+8*ch;
            require(half(data,at+4)==1000+100*ch&&half(data,at+6)==4000,"external PWM pulse mismatch");
            if(ch<2 && half(data,at+4)!=1000+100*(1-ch)) swappedCaught=true;
        }
        require(swappedCaught,"swapped PWM negative did not discriminate");
        enabled=510;edges(100);
        auto off=command(2,10);require(half(off,37)==510&&half(off,39)==510,"disabled channel accepted");
        std::puts("PASS Gazebo fixture: serial CRC/framing, queued BMI register transactions, edge widths/periods and OE, five negative controls");
    }
};
int main(){try{Bench b;b.run();return 0;}catch(const std::exception& e){std::fprintf(stderr,"%s\n",e.what());return 1;}}
