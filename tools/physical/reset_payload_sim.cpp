#include "VResetPayloadMiter.h"
#include "verilated.h"
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <random>
#include <stdexcept>

#ifndef T44_CASE
#error T44_CASE must select SPI=0, AON_SPI=1 or UART=2
#endif

int main(int argc,char **argv) {
  if(argc!=2)return 2;
  const unsigned seed=std::strtoul(argv[1],nullptr,0);
  auto context=std::make_unique<VerilatedContext>();
  context->randReset(2);context->randSeed(seed);
  auto dut=std::make_unique<VResetPayloadMiter>(context.get());auto &d=*dut;
  std::mt19937 random(seed);uint64_t edges=0,active=0,reads=0;
  bool checking=false;
  auto eval=[&]() {
    d.eval();
    if(checking && d.trigger)throw std::runtime_error("RESET_PAYLOAD_MISMATCH");
  };
  auto tick=[&]() {
    d.in_clk=0;eval();
#if T44_CASE!=2
    d.in_miso=random()&1;
#endif
    d.in_clk=1;eval();++edges;
#if T44_CASE!=2
    if(d.gold_cs_n!=(T44_CASE==0?3:1))++active;
#else
    if(!d.gold_tx || d.gold_dmaRxRequest)++active;
#endif
    d.in_clk=0;eval();context->timeInc(1);
  };
  auto clocks=[&](int count){for(int i=0;i<count;++i)tick();};
  const uint32_t base=T44_CASE==0?0x40010300u:T44_CASE==1?0x40020000u:0x40010000u;
  d.in_clk=0;d.in_reset_n=1;d.in_bus_req=0;d.in_bus_bits_addr=base;
  d.in_bus_bits_wdata=0;d.in_bus_bits_be=15;d.in_bus_bits_we=0;
  d.in_bus_bits_origin=T44_CASE==1?0:1;
#if T44_CASE==2
  d.in_rx=1;d.in_sleepRequest=0;d.in_sleepMode=0;
#else
  d.in_miso=0;
#if T44_CASE==0
  d.in_timeNow=0;
#endif
#endif
  eval();d.in_reset_n=0;checking=true;eval();clocks(3);
  d.in_reset_n=1;eval();clocks(4);
  auto access=[&](uint32_t offset,bool write,uint32_t value=0u) {
    d.in_bus_bits_addr=base+offset;d.in_bus_bits_we=write;d.in_bus_bits_wdata=value;
    d.in_bus_req=1;eval();bool granted=false;
    for(int n=0;n<32;++n){bool g=d.gold_bus_gnt;tick();if(g){granted=true;break;}}
    if(!granted)throw std::runtime_error("BUS_GRANT_MISSING");
    d.in_bus_req=0;eval();bool replied=false;uint32_t result=0;
    for(int n=0;n<32;++n){
      if(d.gold_bus_rvalid){if(d.gold_bus_err)throw std::runtime_error("UNEXPECTED_BUS_ERROR");
        result=d.gold_bus_rdata;replied=true;tick();break;}
      tick();
    }
    if(!replied)throw std::runtime_error("BUS_REPLY_MISSING");return result;
  };
  auto reset=[&]() {
    // A complete pulse while the clock is stopped must cancel the old payload.
    d.in_bus_req=0;d.in_reset_n=0;eval();d.in_reset_n=1;eval();clocks(4);
  };
  try {
    for(unsigned lap=0;lap<64;++lap) {
      reset();
#if T44_CASE==0
      access(0,true,1|((lap&1)<<1));access(4,true,3+(lap%2));access(12,true,1);
      for(int i=0;i<8;++i)access(16,true,random()&255);
      access(8,true,8);access(12,true,2);clocks(8*16*(3+lap%2)+16);
      for(int i=0;i<8;++i){access(20,false);++reads;access(12,true,4);}
      for(int i=0;i<8;++i)access(16,true,random()&255);
      access(12,true,2);clocks(1+(lap%50));reset();
#elif T44_CASE==1
      access(0,true,1|((lap&1)<<1));access(16,true,1+(lap%3));access(20,true,8);
      for(int i=0;i<8;++i)access(8,true,random()&255);
      access(24,true,1);clocks(8*16*(1+lap%3)+16);
      for(int i=0;i<8;++i){access(12,false);++reads;}
      for(int i=0;i<8;++i)access(8,true,random()&255);
      access(24,true,1);clocks(1+(lap%31));reset();
#else
      d.in_rx=1;access(0,true,3);access(4,true,8192);access(8,true,1);clocks(16);
      for(int i=0;i<8;++i)access(12,true,random()&255);
      for(int i=0;i<8;++i) {
        unsigned byte=random()&255;d.in_rx=0;clocks(8);
        for(int b=0;b<8;++b){d.in_rx=(byte>>b)&1;clocks(8);}
        d.in_rx=1;clocks(16);
        if(!(access(20,false)&2))throw std::runtime_error("UART_RECEIVE_NOT_EXERCISED");
        if(access(16,false)!=byte)throw std::runtime_error("UART_WIRE_DATA");
        ++reads;access(8,true,2);
      }
      d.in_rx=0;clocks(1+(lap%40));reset();d.in_rx=1;
#endif
    }
    if(active==0 || reads!=512)throw std::runtime_error("VACUOUS_PAYLOAD_TEST");
    std::printf("PASS RESET_PAYLOAD seed=%u edges=%llu active=%llu reads=%llu\n",seed,
      (unsigned long long)edges,(unsigned long long)active,(unsigned long long)reads);
    return 0;
  } catch(const std::exception &e) {
    std::fprintf(stderr,"FAIL %s seed=%u edge=%llu\n",e.what(),seed,(unsigned long long)edges);return 1;
  }
}
