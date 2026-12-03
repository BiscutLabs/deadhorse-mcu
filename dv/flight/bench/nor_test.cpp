#include "VBenchNor.h"
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <vector>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    std::ifstream file(argv[1],std::ios::binary);
    std::vector<unsigned char> expected((std::istreambuf_iterator<char>(file)), {});
    if (expected.size()!=65536) return 2;
    VBenchNor d;
    auto clocks=[&](unsigned n) {
        while(n--) { d.clk=0; d.eval(); d.clk=1; d.eval(); }
    };
    auto idle=[&]() { d.cs=1; d.sclk=0; d.externalDq1=0; clocks(6); };
    auto byte=[&](unsigned data) {
        unsigned response=0;
        for(int i=7;i>=0;--i) {
            d.mosi=(data>>i)&1; d.sclk=0; clocks(6);
            response=(response<<1)|d.miso;
            d.sclk=1; clocks(6);
        }
        d.sclk=0; clocks(6);
        return response;
    };
    auto select=[&]() { idle(); d.cs=0; clocks(6); };
    d.csDisabled=0;
    select(); byte(5); if(byte(0)!=0) return 3;
    select(); byte(0x20); byte(0); idle(); // abort a non-read command
    for(unsigned address=0;address<=expected.size();address+=4) {
        select(); byte(3); byte(address>>16); byte(address>>8); byte(address);
        for(unsigned i=0;i<4;++i) {
            unsigned target=address<expected.size()?expected[address+i]:255;
            if(byte(0)!=target) {
                std::cerr<<"NOR mismatch at "<<address+i<<"\n"; return 1;
            }
        }
    }
    idle();
    for(unsigned v=0;v<2;++v) { d.externalDq1=v; clocks(1); if(d.miso!=v)return 4; }
    d.csDisabled=1; d.cs=0; d.externalDq1=0; clocks(6); if(d.miso)return 5;
    std::cout<<"PASS all 65536 flash bytes, status, abort, high address and idle passthrough\n";
}
