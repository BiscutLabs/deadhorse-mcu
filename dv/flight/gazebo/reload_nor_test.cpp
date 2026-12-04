// Direct bench NOR pin check for logical ABI3 directory addresses outside the backing RAM.
#include "VBenchNor.h"
#include <array>
#include <cstdint>
#include <cstdio>
#include <stdexcept>

class Nor {
    VBenchNor d;
    void clocks(unsigned n){
        while(n--){d.clk=0;d.eval();d.clk=1;d.eval();}
    }
    uint8_t transfer(uint8_t tx){
        uint8_t rx=0;
        for(int b=7;b>=0;--b){
            d.mosi=(tx>>b)&1;clocks(6);
            rx=(rx<<1)|d.miso;d.sclk=1;clocks(6);d.sclk=0;
        }
        return rx;
    }
public:
    Nor(){
        d.clk=0;d.cs=1;d.csDisabled=0;d.sclk=0;d.mosi=0;d.externalDq1=1;
        d.host_write=0;d.host_data=0;d.host_address=0;clocks(12);
    }
    void store(unsigned address,uint32_t word){
        d.host_address=address/4;d.host_data=word;d.host_write=1;clocks(1);
        d.host_write=0;clocks(2);
    }
    uint32_t read(unsigned address){
        d.cs=0;clocks(12);
        transfer(0x03);transfer(address>>16);transfer(address>>8);transfer(address);
        uint32_t value=0;
        for(unsigned i=0;i<4;++i) value=(value<<8)|transfer(0);
        d.cs=1;clocks(12);
        return value;
    }
};

int main(){
    Nor nor;
    // Map the upper directory, the entire first 32-byte B header prefix, and
    // the last word of both the declared 128 KiB NOR and the SPI address space.
    const std::array<unsigned,12> upper={0x10000,0x11000,0x11004,0x11008,0x1100c,
        0x11010,0x11014,0x11018,0x1101c,0x19000,0x1fffc,0xfffffc};
    for(unsigned a:upper){
        unsigned low=a&65535;
        uint32_t marker=0x8c5a70f1u^(low*0x5789u);
        nor.store(low,marker);
        uint32_t lower=nor.read(low),actual=nor.read(a);
        if(lower!=marker || actual!=0xffffffffu || lower==actual){
            std::fprintf(stderr,"SPI 0x%06x read %08x, low alias %08x expected %08x\n",a,actual,lower,marker);
            return 1;
        }
    }
    std::puts("PASS SPI opcode 03 at 12 high addresses returned ffffffff; each stored low alias returned its non-erased marker. B header 0x11000 differs from golden header 0x1000.");
}
