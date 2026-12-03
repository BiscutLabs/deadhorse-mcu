#include "VFpgaBoardFixture.h"
#include "verilated.h"
#include "nor.hpp"
#include "pad_e2e.hpp"
#include "enumerate.hpp"
#include "bist.hpp"
#include <fstream>
#include <iterator>

int main(int argc,char** argv) {
    try {
        if(argc < 5 || argc > 6) throw std::runtime_error("scenario request.bin flash.bin reply-prefix [+fault]");
        bool recovery=std::string(argv[1])=="recovery";
        bool bulk=std::string(argv[1])=="native-usb" || std::string(argv[1])=="native-usb-fault";
        std::string scenario=argv[1];
        std::ifstream flashFile(argv[3],std::ios::binary), reqFile(argv[2],std::ios::binary);
        std::vector<uint8_t> flash((std::istreambuf_iterator<char>(flashFile)),{});
        std::vector<uint8_t> request((std::istreambuf_iterator<char>(reqFile)),{});
        if(flash.empty() || request.empty()) throw std::runtime_error("missing firmware or request");
        Nor nor(recovery ? std::vector<uint8_t>(1<<20,255) : flash);
        VerilatedContext context;
        context.commandArgs(argc,argv);
        VFpgaBoardFixture d(&context);
        d.inputs=(1<<4)|(7<<6)|(1<<9)|(recovery?0:(1<<11));
        d.reset_n=0;d.brownout=0;d.boot_switch=recovery;d.wake_button=0;
        d.external_enable=(UINT64_C(1)<<20)|(UINT64_C(3)<<16);
        d.external_data=(UINT64_C(1)<<20)|(UINT64_C(3)<<16);
        d.gpio_bias=0;
        unsigned bit=0,byte=0; bool previous=true,decode=false,receiving=false;
        uint64_t ticks=0,sample=0;
        std::vector<uint8_t> reply;
        auto evaluate=[&](){
            d.eval();
            unsigned value=nor.update((d.observed>>23)&1,(d.observed>>18)&1,(d.observed>>19)&15,(d.drive>>19)&15);
            auto data=(d.external_data&~(UINT64_C(1)<<20))|(uint64_t(value&2)<<19);
            if(d.external_data!=data){d.external_data=data;d.eval();}
        };
        auto tick=[&](){
            ++ticks;
            uint64_t end=context.time()+((ticks%3==2)?10416:10417);
            evaluate();
            while(d.eventsPending() && d.nextTimeSlot()<=end){context.time(d.nextTimeSlot());evaluate();}
            context.time(end);
            bool tx=(d.observed>>9)&1;
            if(decode) {
                if(!receiving && previous && !tx){receiving=true;bit=0;byte=0;sample=ticks+1250;}
                if(receiving && ticks==sample) {
                    if(bit<8){byte|=unsigned(tx)<<bit;bit++;sample+=834;}
                    else{if(!tx)throw std::runtime_error("UART stop bit");reply.push_back(byte);receiving=false;}
                }
            }
            previous=tx;
        };
        auto wait=[&](uint64_t n){while(n--)tick();};
        auto checkRelease=[&](unsigned epoch) {
            const auto mask=(UINT64_C(1)<<1)|(UINT64_C(1)<<3);
            if((d.drive|d.external_enable)&mask) throw std::runtime_error("GPIO driven during reset");
            for(unsigned v:{0,1,0}){d.gpio_bias=v;wait(12);if((d.observed&mask)!=(v?mask:0))throw std::runtime_error("reset bias mismatch");}
            std::cout<<"WIRE epoch="<<epoch<<" reset_gpio_bias=010 observed=010\n";
        };
        evaluate();
        wait(3100000); // 32.3 ms includes the board's fixed 30 ms regulator startup + 1 ms POR.
        if(!(d.led&1)||!d.vadj_en||d.set_vadj!=3) throw std::runtime_error("MMCM lock or VADJ startup failed");
        if(scenario=="buttons") {
            d.reset_n=1;
            wait(1200);
            // Walk through every offset of the 1 MHz reference with single
            // simulation-tick presses. Observe the package/model inputs.
            for (bool brown : {false,true}) {
                for (unsigned phase=0;phase<96;++phase) {
                    wait((phase+96-ticks%96)%96);
                    if (brown) d.brownout=1; else d.reset_n=0;
                    tick();
                    if (brown) d.brownout=0; else d.reset_n=1;
                    unsigned asserted=0, edges=0;
                    bool previous=false;
                    for (unsigned i=0;i<960;++i) {
                        tick();
                        bool active=brown ? d.package_supply_mv==3000 : !d.package_reset_n;
                        if (active && !previous) ++edges;
                        if (active) ++asserted;
                        previous=active;
                    }
                    if (edges!=1 || asserted<95 || previous)
                        throw std::runtime_error("button pulse missed, repeated or truncated");
                }
            }
            std::cout<<"PASS both package reset controls at 96 reference offsets\n";
            d.final();return 0;
        }
        if(scenario=="bist"){
            d.boot_switch=1;
            checkBoardBist(d,wait);
            d.final(); return 0;
        }
        if(!recovery && scenario!="application" && scenario!="enumerate" && !bulk){
            auto until=[&](auto condition,uint64_t limit,const char* message){
                auto stop=ticks+limit;
                while(!condition() && ticks<stop)tick();
                if(!condition())throw std::runtime_error(message);
            };
            constexpr uint64_t gpio0=1ull<<1,gpio2=1ull<<3;
            auto marker=[&](bool a,bool b){return (d.drive&(gpio0|gpio2))==(gpio0|gpio2) && bool(d.observed&gpio0)==a && bool(d.observed&gpio2)==b;};
            d.reset_n=1;
            until([&]{return marker(true,false);},96000000,"application startup marker timeout");
            if(scenario=="pin"){d.reset_n=0;wait(150000);d.reset_n=1;}
            else if(scenario=="button"){
                until([&]{return !(d.observed&1);},96000000,"OSC_EN did not go low");
                for(unsigned hold=0;hold<300000;++hold){tick();if(d.observed&1)throw std::runtime_error("OSC_EN rose without wake");}
                d.wake_button=1;wait(20000);d.wake_button=0;
                until([&]{return d.observed&1;},96000000,"OSC_EN did not return");
            }else if(scenario=="ndm"){
                // RISC-V debug 0.13: TAP DMI IR=0x11, 7 address bits, DMCONTROL=0x10.
                auto scan=[&](bool tms,bool tdi){d.inputs=(d.inputs&~(7u<<3))|(unsigned(tms)<<4)|(unsigned(tdi)<<5);wait(48);d.inputs|=1u<<3;wait(48);};
                for(unsigned i=0;i<6;i++)scan(true,false);scan(false,false);
                auto reg=[&](bool ir,unsigned width,uint64_t value){
                    scan(true,false);if(ir)scan(true,false);scan(false,false);scan(false,false);
                    for(unsigned i=0;i<width;i++)scan(i+1==width,(value>>i)&1);
                    scan(true,false);scan(false,false);
                    for(unsigned i=0;i<16;i++)scan(false,false);
                };
                reg(true,5,0x11);
                auto dm=[&](unsigned control){reg(false,41,(0x10ull<<34)|(uint64_t(control)<<2)|2);};
                dm(1);dm(3);wait(150000);dm(1);
            }else if(scenario!="perfwd" && scenario!="litewd"){throw std::runtime_error("unknown scenario");}
            until([&]{return marker(false,true)||marker(true,true);},96000000,"completion marker timeout");
            if(marker(true,true))throw std::runtime_error("firmware rejected reset cause or wake payload");
            std::cout<<"PASS production-ROM "<<scenario<<" initial and completion markers, ticks="<<ticks<<"\n";
            d.final();return 0;
        }
        for(unsigned epoch=0;epoch<2;epoch++){
            if(!recovery)checkRelease(epoch);
            d.reset_n=1;
            if(recovery){
                wait(9600000);
                reply.clear();receiving=false;previous=(d.observed>>9)&1;decode=true;
                if(!previous)throw std::runtime_error("UART idle failed");
                for(unsigned b:request){
                    d.inputs&=~(1<<6);wait(834);
                    for(unsigned i=0;i<8;i++){d.inputs=(d.inputs&~(1<<6))|(((b>>i)&1)<<6);wait(834);}
                    d.inputs|=1<<6;wait(834);
                }
                auto deadline=ticks+96000000;
                while((reply.empty()||reply.back()!=0)&&ticks<deadline)tick();
                if(reply.empty()||reply.back()!=0) throw std::runtime_error("recovery response timeout");
                std::ofstream out(std::string(argv[4])+std::to_string(epoch),std::ios::binary);
                out.write(reinterpret_cast<const char*>(reply.data()),reply.size());
                decode=false;
            } else if(scenario=="enumerate" || bulk){
                enumerate(d,tick,bulk);
            } else {
                runPadApplication(d,tick,0,epoch);
            }
            if(!epoch){
                d.reset_n=0;d.brownout=1;d.external_enable&=~(UINT64_C(1)<<1);
                wait(100000);
                d.inputs|=1<<11;d.brownout=0;wait(100000);
            }
        }
        d.final();
        std::cout<<"PASS board "<<argv[1]<<" initial and brownout restart, ticks "<<ticks<<"\n";
        return 0;
    } catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}
}
