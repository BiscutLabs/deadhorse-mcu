// Independent full-geometry check at the J13 UART, MCU NOR pins and reset output.
#include "VReloadableStreamBench.h"
#include <array>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>

using Bytes = std::vector<uint8_t>;
constexpr unsigned Session=0x531a, Blocks=4096, BlockBytes=16;
constexpr unsigned Info=0x10, Begin=0x11, Write=0x12, Read=0x13, Boot=0x14, Ident=0x15;
static void need(bool pass,const std::string &why) {
    if (!pass) throw std::runtime_error(why);
}
static void append(Bytes &b,uint32_t word,unsigned count) {
    for(unsigned i=0;i<count;++i) b.push_back(word>>(8*i));
}
static uint32_t little(const Bytes &b,unsigned offset,unsigned count) {
    uint32_t word=0;
    for(unsigned i=0;i<count;++i) word|=uint32_t(b.at(offset+i))<<(8*i);
    return word;
}
static uint16_t linkCrc(const Bytes &b,size_t begin,size_t end) {
    uint16_t r=0xffff;
    for(size_t i=begin;i<end;++i){
        r^=uint16_t(b[i])<<8;
        for(unsigned bit=0;bit<8;++bit) r=(r&0x8000)?(r<<1)^0x1021:r<<1;
    }
    return r;
}
static uint32_t imageCrc(uint32_t prior,const Bytes &b) {
    uint32_t r=~prior;
    for(auto v:b){
        r^=v;
        for(unsigned bit=0;bit<8;++bit) r=(r>>1)^((r&1)?0xedb88320u:0);
    }
    return ~r;
}
struct Reply {uint8_t kind; uint32_t seq; Bytes body;};

class Fixture {
    VReloadableStreamBench top;
    unsigned rxBit=0,rxDelay=0,rxByte=0;
    size_t offset=0;
    Bytes uart;
    bool watchHold=false,lastHold=false;
public:
    uint64_t resetRises=0,resetFalls=0,cycles=0,assertedAt=0,lastHoldClocks=0;
    unsigned session=Session;
#ifdef BENCH_ETHERNET
#include "ethernet/fixture_checks.hh"
#endif
    Fixture(){
        top.clk=0; top.up=0; top.serialIn=1; top.cs=1; top.sclk=0; top.mosi=0;
        top.spiDisabled=0; top.actuator=0; top.disabled=511; top.crsfSense=1;
        top.extraEvent_flashCs=1; top.extraEvent_flashDisabled=0; top.extraEvent_flashSclk=0; top.extraEvent_flashMosi=0; top.extraEvent_flashExternalMiso=1;
        run(32);top.up=1;run(64);need(top.extraEvent_holdReset,"reset must start held");
        lastHold=top.extraEvent_holdReset;watchHold=true;
    }
    void run(unsigned count) {
        for(unsigned i=0;i<count;++i){
            top.clk=0;top.eval();
#ifdef BENCH_ETHERNET
            sampleNetwork();
#endif
            top.clk=1;top.eval();++cycles;
            if(watchHold && lastHold!=bool(top.extraEvent_holdReset)){
                if(top.extraEvent_holdReset){++resetRises;assertedAt=cycles;}
                else {++resetFalls;lastHoldClocks=cycles-assertedAt;}
                lastHold=top.extraEvent_holdReset;
            }
            if(!rxBit){
                if(!top.serialOut){rxBit=1;rxDelay=77;rxByte=0;}
            } else if(rxDelay) --rxDelay;
            else if(rxBit<=8){
                rxByte|=unsigned(top.serialOut)<<(rxBit-1);++rxBit;rxDelay=51;
            } else {
                need(top.serialOut,"UART stop bit");uart.push_back(rxByte);rxBit=0;
            }
        }
    }
    bool holding() const { return top.extraEvent_holdReset; }
    void restart(){
        top.up=0;run(64);top.up=1;run(64);need(holding(),"board reset must hold MCU");
    }
    void send(unsigned kind,unsigned seq,const Bytes &data={},bool corrupt=false,unsigned sender=0) {
        Bytes b{'D','2',uint8_t(kind),uint8_t(data.size())};
        append(b,sender?sender:session,2);append(b,seq,4);b.insert(b.end(),data.begin(),data.end());
        append(b,linkCrc(b,2,b.size())^(corrupt?1:0),2);
        for(auto v:b){
            top.serialIn=0;run(52);
            for(unsigned j=0;j<8;++j){top.serialIn=(v>>j)&1;run(52);}
            top.serialIn=1;run(52);
        }
    }
    Reply next(){
        for(unsigned wait=0;wait<256;++wait){
            if(uart.size()-offset>=12){
                auto n=uart[offset+3];
                if(uart.size()-offset>=size_t(12+n)){
                    const auto at=offset;offset+=12+n;
                    need(uart[at]=='D' && uart[at+1]=='2' && little(uart,at+4,2)==session,"UART framing/session");
                    need(linkCrc(uart,at+2,offset-2)==little(uart,offset-2,2),"reply CRC");
                    return {uart[at+2],little(uart,at+6,4),Bytes(uart.begin()+at+10,uart.begin()+offset-2)};
                }
            }
            run(520);
        }
        throw std::runtime_error("timeout waiting for raw UART response");
    }
    Bytes exchange(unsigned kind,unsigned seq,const Bytes &payload={},unsigned status=0){
        send(kind,seq,payload);
        for(unsigned attempts=0;attempts<5;++attempts){
            auto r=next();
            if(r.kind==0x83) continue; // Independent periodic PWM observations when HIL runs.
            need(r.seq==seq,"unsolicited/mis-tagged response to command "+std::to_string(kind));
            if(kind<Info){
                need(r.kind==0x81 && r.body.size()==44,"HIL status response");
            } else {
                need(r.kind==0x85 && r.body.size()>=12 && r.body[0]==kind,"loader response type");
                need(r.body[1]==status,"loader status op="+std::to_string(kind)+" seq="+std::to_string(seq)+
                     " expected="+std::to_string(status)+" observed="+std::to_string(r.body[1]));
                need(r.body[3]==0,"reserved byte");
                size_t extra=(!status && (kind==Ident || kind==Read))?16:0;
                need(r.body.size()==12+extra,"unexpected loader response length");
            }
            return r.body;
        }
        throw std::runtime_error("missing requested response");
    }
    uint8_t shift(uint8_t tx) {
        uint8_t rx=0;
        for(int bit=7;bit>=0;--bit){
            top.extraEvent_flashMosi=(tx>>bit)&1;run(6);rx=(rx<<1)|top.extraEvent_flashMiso;
            top.extraEvent_flashSclk=1;run(6);top.extraEvent_flashSclk=0;
        }
        return rx;
    }
    Bytes nor(uint8_t cmd,uint32_t address,unsigned bytes) {
        top.extraEvent_flashCs=0;run(12);shift(cmd);
        if(cmd==3){shift(address>>16);shift(address>>8);shift(address);}
        Bytes b;
        while(bytes--) b.push_back(shift(0));
        top.extraEvent_flashCs=1;run(18);
        return b;
    }
    void passthrough(){
        for(unsigned disabled=0;disabled<2;++disabled){
            top.extraEvent_flashCs=!disabled;top.extraEvent_flashDisabled=disabled;
            for(unsigned input=0;input<2;++input){
                top.extraEvent_flashExternalMiso=input;run(24);
                need(top.extraEvent_flashMiso==input,"idle NOR passthrough");
            }
        }
        top.extraEvent_flashCs=1;top.extraEvent_flashDisabled=0;run(24);
    }
};

static void progress(const Bytes &r,uint32_t count,uint32_t crc,bool held) {
    need(r[2]==unsigned(held) && little(r,4,4)==count && little(r,8,4)==crc,
         "reset/count/checksum differs from accepted-byte reference at block "+std::to_string(count));
}
static Bytes slice(const Bytes &all,unsigned n,unsigned length=BlockBytes) {
    return Bytes(all.begin()+n,all.begin()+n+length);
}
static void check(const Bytes &image,const Bytes &id) {
    Fixture f;
    auto sum=[](uint32_t c){Bytes b;append(b,c,4);return b;};
    f.passthrough();
    f.exchange(1,8); progress(f.exchange(Info,10),0,0,true);
    auto identity=f.exchange(Ident,15);
    need(Bytes(identity.begin()+12,identity.end())==id,"fixture IDENT bytes");
    f.exchange(Begin,0);
    f.exchange(Write,1,slice(image,16),2);
    f.send(Write,0,slice(image,0),true);
    f.send(Write,0,slice(image,0),false,Session+1);
    f.send(Write,0,Bytes(15,0));
    progress(f.exchange(Info,12),0,0,true);
    auto block=slice(image,0);
    progress(f.exchange(Write,0,block),1,imageCrc(0,block),true);
    f.exchange(Write,0,block,2);
    f.exchange(Boot,2,sum(imageCrc(0,block)),2);
    need(f.resetFalls==0,"incomplete image released MCU");
    f.exchange(1,7);
    f.exchange(Write,1,slice(image,16),2); // A fresh session cannot append to a prior partial upload.
    f.restart();f.exchange(1,9);progress(f.exchange(Info,13),0,0,true);
    progress(f.exchange(Begin,1),0,0,true);
    uint32_t crc=0;
    for(unsigned i=0;i<Blocks;++i){
        block=slice(image,i*BlockBytes);crc=imageCrc(crc,block);
        progress(f.exchange(Write,i,block),i+1,crc,true);
        if((i+1)%1024==0){std::printf("verified %u UART writes\n",i+1);std::fflush(stdout);}
    }
    need(f.resetFalls==0,"uncommitted image released MCU");
    progress(f.exchange(Write,Blocks,block,2),Blocks,crc,true);
    progress(f.exchange(Boot,31,sum(crc^1u),3),Blocks,crc,true);
    need(f.resetFalls==0,"wrong checksum released MCU");
    for(unsigned n=0;n<Blocks;++n){
        auto r=f.exchange(Read,n);
        need(Bytes(r.begin()+12,r.end())==slice(image,n*BlockBytes),"host readback bytes");
        if((n+1)%1024==0){std::printf("verified %u UART reads\n",n+1);std::fflush(stdout);}
    }
    f.exchange(Read,Blocks,{},2);
    f.exchange(Boot,32,sum(crc));f.run(8192);
    need(!f.holding() && f.resetFalls==1,"validated image must start");
    need(f.nor(5,0,2)==Bytes(2,0),"NOR status not ready");
    for(unsigned addr=0;addr<image.size();addr+=4){
        need(f.nor(3,addr,4)==slice(image,addr,4),"SPI byte mismatch at "+std::to_string(addr));
    }
    auto again=f.exchange(Read,Blocks-1);
    need(Bytes(again.begin()+12,again.end())==slice(image,image.size()-16),"read active last block");
    auto rises=f.resetRises;
    f.exchange(Boot,33,sum(crc));f.run(8192);
    need(!f.holding() && f.resetRises==rises+1 && f.resetFalls==2,"same-image warm reboot pulse");
    need(f.lastHoldClocks>=96000,"same-image cold reset pulse too short");
#ifdef BENCH_ETHERNET
    f.checkNetwork();
    f.exchange(1,51);
#endif
    f.send(5,1,Bytes(20,0));auto go=f.exchange(2,40);
    need(little(go,10,2)==1,"HIL did not run");
    progress(f.exchange(Info,41),Blocks,crc,false);f.exchange(Ident,42);
    f.exchange(Begin,43,{},1);f.exchange(Write,0,block,1);f.exchange(Read,0,{},1);
    f.exchange(Boot,44,sum(crc),1);need(!f.holding(),"HIL command disturbed running MCU");
    f.send(1,45,{},false,Session+2);f.exchange(Begin,46,{},1); // Ordinary START must not interrupt a live owner.
    f.session=Session+2;
    f.exchange(1,0x52535421);progress(f.exchange(Info,47),Blocks,crc,false);
    need(f.nor(3,65532,4)==slice(image,65532,4),"failed commands altered active NOR");
    progress(f.exchange(Begin,48),0,0,true);
    need(f.holding(),"new load must hold running MCU");
    auto replacement=slice(image,0);
    for(auto &v:replacement) v^=0x5a;
    progress(f.exchange(Write,0,replacement),1,imageCrc(0,replacement),true);
    const auto fresh=f.exchange(Read,0);
    need(Bytes(fresh.begin()+12,fresh.end())==replacement,"second upload retained bytes from first image");
    f.exchange(Read,1,{},2);f.exchange(Boot,49,sum(crc),2);
    need(f.resetFalls==2,"partial replacement released prior firmware");
    std::printf("PASS 65536 bytes, 4096 CRC-checked UART writes, 4096 UART reads, 16384 SPI word reads, two releases, CRC32=%08x\n",crc);
}
static Bytes file(const char *path){
    std::ifstream input(path,std::ios::binary);
    need(bool(input),"cannot open test input");
    return Bytes(std::istreambuf_iterator<char>(input),{});
}
int main(int argc,char**argv){
    try{
        need(argc==3,"usage: VReloadableStreamBench reference.bin fixture-id.bin");
        auto image=file(argv[1]), id=file(argv[2]);need(image.size()==65536 && id.size()==16,"input length");
        check(image,id);return 0;
    } catch(const std::exception &e){std::fprintf(stderr,"%s\n",e.what());return 1;}
}
