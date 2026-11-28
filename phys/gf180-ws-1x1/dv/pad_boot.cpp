#include "VPadBootTest.h"
#include "verilated.h"
#include "nor.hpp"
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>
#ifdef T45_PAD_APPLICATION
#include "pad_e2e.hpp"
#endif
#ifdef PAD_LITE_CHALLENGE
#include "pad_challenge.hpp"
#endif

int main(int argc,char**argv) {
 try {
  if(argc!=8 && argc!=9)throw std::runtime_error("request response aon-select por-bypass hf-select other scenario [application-flash]");
  const bool backup=std::stoi(argv[5]);
  const std::string other=argv[6],scenario=argv[7];
  const bool missing=scenario=="missing-low" || scenario=="missing-high";
  const bool application=scenario=="application";
  if((other!="low" && other!="high" && other!="toggle") ||
     (!missing && !application && scenario!="recovery") || application!=(argc==9))
    throw std::runtime_error("Invalid clock scenario");
  std::ifstream file(argv[1],std::ios::binary);
  std::vector<uint8_t> request((std::istreambuf_iterator<char>(file)),{}),reply;
  if(request.empty())throw std::runtime_error("empty host request");
  std::vector<uint8_t> flash;
  if(application) {
   std::ifstream image(argv[8],std::ios::binary);
   flash.assign(std::istreambuf_iterator<char>(image),{});
   if(flash.empty())throw std::runtime_error("Empty application flash");
  }else flash.assign(1<<20,255);
  VerilatedContext context;VPadBootTest d(&context);Nor nor(std::move(flash));
  d.wall_clock=0;d.gpio_bias=0;d.select_backup=backup;d.reset_n=0;d.model_lfClock=0;d.model_porReference=0;d.model_supplyMv=0;
  d.inputs=(1<<4)|(7<<6)|(1<<9)|(std::stoi(argv[3])<<1)|(std::stoi(argv[4])<<2);
  d.external_enable=UINT64_C(0x00fe)|(UINT64_C(3)<<16)|(UINT64_C(1)<<20)|(UINT64_C(3)<<34)|(UINT64_C(7)<<37);
  d.external_data=(UINT64_C(1)<<2)|(UINT64_C(3)<<16)|(UINT64_C(1)<<20);
  if(application) {
   d.inputs|=1<<11; // Conditioned VBUS.
   d.external_data&=~(UINT64_C(1)<<2); // GPIO1 BOOT_MODE, normal ROM.
   // Leave both GPIO0 sense and GPIO2 echo, and the USB pair, released through boot.
   d.external_enable&=~((UINT64_C(1)<<1)|(UINT64_C(1)<<3)|(UINT64_C(3)<<34));
  }
  bool selected=scenario=="missing-high",unused=other=="high";
  auto boardClocks=[&](){d.clk=backup?unused:selected;d.backup=backup?selected:unused;};
  boardClocks();
  uint64_t ticks=0,sample=0;int bit=-1;unsigned byte=0;bool previous=true,decode=false;
  bool monitor=false,savedRoot=false,mainLevel=false;
  unsigned rootChanges=0,dividerEdges=0;
  uint64_t lastMain=0;
#ifdef PAD_LITE_CHALLENGE
  PackageFlashReads imageReads;
#endif
  auto evaluate=[&](){
   d.eval();
   // Independent flash peer sees only physical serial pins and output enables.
#ifdef PAD_LITE_CHALLENGE
   imageReads.observe((d.observed>>23)&1,nor);
#endif
   unsigned value=nor.update((d.observed>>23)&1,(d.observed>>18)&1,(d.observed>>19)&15,(d.drive>>19)&15);
   d.external_data=(d.external_data&~(UINT64_C(1)<<20))|(uint64_t(value&2)<<19);d.eval();
   if(monitor && bool(d.selected_clock)!=savedRoot)++rootChanges;
   savedRoot=d.selected_clock;
  };
  // Host time and both AON sources advance even if both HF pads are static.
  // Unselected edges have their own period and phase; they can fall between host ticks.
  constexpr uint64_t interval=10417,unusedHalfPeriod=13709;
  uint64_t nextUnused=23771;
  auto tick=[&]() {
   ++ticks;d.wall_clock=!d.wall_clock;
   if(!missing)selected=!selected;
   boardClocks();rootChanges=0;
   if(ticks%1500==0){d.model_lfClock=!d.model_lfClock;d.inputs^=1;}
   if(ticks%48==0)d.model_porReference=!d.model_porReference;
   // Timed foundry pads: service every scheduled event before the next clock edge.
   const uint64_t end=context.time()+interval;evaluate();
   while(true) {
    uint64_t when=end;
    if(d.eventsPending())when=std::min(when,d.nextTimeSlot());
    if(other=="toggle")when=std::min(when,nextUnused);
    context.time(when);
    if(other=="toggle" && when==nextUnused){unused=!unused;nextUnused+=unusedHalfPeriod;boardClocks();}
    evaluate();
    if(when==end)break;
   }
   if(monitor) {
    if(missing && (rootChanges || bool(d.selected_clock)!=selected))
     throw std::runtime_error("Unselected clock reached selected root");
    if(!missing && (rootChanges!=1 || bool(d.selected_clock)!=selected))
     throw std::runtime_error("Selected clock edge mismatch");
    if(missing && (d.status & 0x0e))
     throw std::runtime_error("Main activity or qualification with selected clock missing");
    bool main=bool(d.status & 4);
    if(!missing && (d.status & 0x0a)==0x0a && dividerEdges<25) {
     if(main!=mainLevel) {
      if(lastMain && ticks-lastMain!=6)throw std::runtime_error("Main clock duty or divide-by-six mismatch");
      ++dividerEdges;lastMain=ticks;
     }
    }else lastMain=0;
    mainLevel=main;
   }
   if(!(d.observed&1))throw std::runtime_error("OSC_EN not high during boot/reset");
   bool tx=(d.observed>>9)&1;
   if(decode) {
    if(bit<0&&previous&&!tx){bit=0;byte=0;sample=ticks+1250;}
    if(bit>=0&&ticks==sample){
     if(bit<8){byte|=unsigned(tx)<<bit;bit++;sample+=834;}
     else {if(!tx)throw std::runtime_error("pad UART stop bit");reply.push_back(byte);bit=-1;}
    }
   }
   previous=tx;
  };
  auto wait=[&](uint64_t n){while(n--)tick();};
  // Reset defaults drive OSC_EN after the first pad propagation interval.
  d.eval();
  while(d.eventsPending()&&d.nextTimeSlot()<=20000){context.time(d.nextTimeSlot());d.eval();}
  context.time(20000);d.eval();
  auto checkReleasedGpios=[&](unsigned epoch) {
   const uint64_t pins=(UINT64_C(1)<<1)|(UINT64_C(1)<<3);
   if(d.external_enable & pins)throw std::runtime_error("Tester still drives GPIO under reset");
   for(unsigned level : {0,1,0}) {
    d.gpio_bias=level; wait(12);
    if((d.observed & pins)!=(level?pins:0))throw std::runtime_error("GPIO pads did not follow reset bias");
   }
   std::cout<<"WIRE epoch="<<epoch<<" reset_gpio_bias=010 observed=010\n";
  };
  d.model_supplyMv=3300;wait(100000);
  if(application)checkReleasedGpios(0);
  d.reset_n=1;
  monitor=true;savedRoot=d.selected_clock;
  if(missing) {
   wait(15000000); // 156.255 ms, beyond the default startup deadline of 4096 AON ticks.
   if(!(d.status&1))throw std::runtime_error("AON did not release with HF absent");
   d.final();std::cout<<"PASS AON active, no selected edges or main qualification ticks="<<ticks<<"\n";return 0;
  }
#ifdef T45_PAD_APPLICATION
  if(application) {
#ifdef PAD_LITE_CHALLENGE
   try {
    challengePackage(d,tick,backup);
   } catch (...) {
    imageReads.requireBothImages();
    throw;
   }
   imageReads.requireBothImages();
   d.final();
   std::cout<<"PACKAGE CHALLENGE PASS echo=1001101 both_images_read source="<<backup<<"\n";
   return 0;
#else
   for(unsigned epoch=0;epoch<2;epoch++) {
    runPadApplication(d,tick,unsigned(backup),epoch);
    if(dividerEdges<25)throw std::runtime_error("No qualified /6 measurement during application");
    if(epoch==0) {
     monitor=false;dividerEdges=0;lastMain=0;
     d.external_enable &= ~(UINT64_C(1)<<1);
     d.reset_n=0;
     if(!std::stoi(argv[4]))d.model_supplyMv=0;
     wait(100000);d.inputs|=1<<11;d.model_supplyMv=3300;wait(100000);
     checkReleasedGpios(1);
     d.reset_n=1;monitor=true;savedRoot=d.selected_clock;
    }
   }
   d.final();std::cout<<"PASS normal boot package application source="<<backup<<"\n";return 0;
#endif
  }
#endif
  for(unsigned epoch=0;epoch<2;epoch++) {
   wait(9600000);reply.clear();bit=-1;previous=(d.observed>>9)&1;decode=true;
   if(!previous){std::cerr<<"status="<<unsigned(d.status)<<" oe="<<std::hex<<d.drive<<" pads="<<d.observed<<std::dec<<" ticks="<<ticks<<"\n";throw std::runtime_error("UART did not reach idle");}
   for(uint8_t b:request){
    d.inputs&=~(1<<6);wait(834);
    for(unsigned i=0;i<8;i++){d.inputs=(d.inputs&~(1<<6))|(((b>>i)&1)<<6);wait(834);}
    d.inputs|=1<<6;wait(834);
   }
   uint64_t deadline=ticks+96000000;
   while((reply.empty()||reply.back()!=0)&&ticks<deadline)tick();
   if(reply.empty()||reply.back()!=0)throw std::runtime_error("no UART response through pads");
   std::ofstream output(std::string(argv[2])+std::to_string(epoch),std::ios::binary);
   output.write(reinterpret_cast<const char*>(reply.data()),reply.size());output.close();
   decode=false;
   if(dividerEdges<25)throw std::runtime_error("No qualified /6 measurement during recovery");
   if(epoch==0){
    monitor=false;dividerEdges=0;lastMain=0;d.reset_n=0;
    // Normal mode requires a POR cold reset for a fresh recovery boot. A warm
    // pin reset without a committed bundle correctly fails closed (T41/C4).
    if(!std::stoi(argv[4]))d.model_supplyMv=0;
    wait(100000);d.model_supplyMv=3300;wait(100000);d.reset_n=1;monitor=true;savedRoot=d.selected_clock;
   }
  }
  std::cout<<"PASS pad ROM recovery and cold-reset reboot ticks="<<ticks<<"\n";
  d.final();return 0;
 }catch(const std::exception&e){std::cerr<<e.what()<<"\n";return 1;}
}
