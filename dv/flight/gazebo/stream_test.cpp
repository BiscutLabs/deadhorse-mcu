#include "VStreamBench.h"
#include <array>
#include <cstdint>
#include <cstdio>
#include <stdexcept>
#include <string>
#include <vector>

using Bytes = std::vector<uint8_t>;
static void require(bool ok, const char *s) { if (!ok) throw std::runtime_error(s); }
static unsigned val(const Bytes &b,size_t at,unsigned n) {
    unsigned x=0; for(unsigned i=0;i<n;i++)x|=unsigned(b.at(at+i))<<(8*i);return x;
}
static void add(Bytes &b,unsigned v,unsigned n){for(unsigned i=0;i<n;i++)b.push_back(v>>(8*i));}
static unsigned crc(const Bytes &b,size_t start,size_t end){
    unsigned c=0xffff;
    for(size_t i=start;i<end;i++)for(unsigned bit=128;bit;bit>>=1){
        bool changed=bool(c&0x8000)!=bool(b[i]&bit);c=(c<<1)&0xffff;if(changed)c^=0x1021;
    }
    return c;
}
struct Record{unsigned kind,seq;Bytes body;};
struct SerialReader{
    int state=0,wait=0;unsigned byte=0;Bytes bytes;
    void sample(bool line,unsigned period){
        if(!state){if(!line){state=1;wait=period+period/2-1;byte=0;}return;}
        if(wait){--wait;return;}
        if(state<=8){byte|=unsigned(line)<<(state-1);++state;wait=period-1;return;}
        require(line,"UART stop bit");bytes.push_back(byte);state=0;
    }
};
class Test {
 public:
    VStreamBench d;
    SerialReader host,radio; uint64_t ticks=0; unsigned mask=511,session=0xa29c;
    bool connected=true;
    size_t parsed=0; std::vector<Record> frames;
    Test(){d.clk=0;d.up=0;d.serialIn=1;d.cs=1;d.sclk=0;d.mosi=0;d.spiDisabled=0;run(10);d.up=1;run(100);}
    void run(unsigned cycles){
        for(unsigned k=0;k<cycles;k++){
            d.disabled=(~mask)&511;unsigned pwm=0;
            for(unsigned i=0;i<9;i++){if((ticks/48)%4000<1000+i*87)pwm|=1u<<i;}
            d.actuator=pwm;d.crsfSense=connected?d.crsfTx:1;
            d.clk=0;d.eval();d.clk=1;d.eval();++ticks;
            host.sample(d.serialOut,52);radio.sample(d.crsfTx,114);
        }
    }
    void byte(unsigned b){
        d.serialIn=0;run(52);for(unsigned i=0;i<8;i++){d.serialIn=(b>>i)&1;run(52);}
        d.serialIn=1;run(52);
    }
    void send(unsigned op,unsigned id,Bytes payload={},bool broken=false){
        Bytes b={'D','2',uint8_t(op),uint8_t(payload.size())};add(b,session,2);add(b,id,4);
        b.insert(b.end(),payload.begin(),payload.end());add(b,crc(b,2,b.size())^(broken?1:0),2);
        for(auto octet:b)byte(octet);
    }
    void parse(){
        auto &b=host.bytes;
        while(b.size()-parsed>=12){
            size_t i=parsed, len=b[i+3], n=12+len;
            require(b[i]=='D'&&b[i+1]=='2'&&val(b,i+4,2)==session,"status/session framing");
            if(b.size()-i<n)break;
            require(crc(b,i+2,i+n-2)==val(b,i+n-2,2),"stream response CRC");
            frames.push_back({b[i+2],val(b,i+6,4),Bytes(b.begin()+i+10,b.begin()+i+10+len)});
            parsed+=n;
        }
    }
    Bytes get(unsigned kind,unsigned seq){
        // A status reply can follow a 69-byte PWM packet already on the wire.
        // Budget one such packet, a complete reply and four byte times.
        for(unsigned extra=0;extra<130*521;extra+=521){
            parse();for(auto &r:frames)if(r.kind==kind&&r.seq==seq)return r.body;
            run(521);
        }
        throw std::runtime_error("missing event kind "+std::to_string(kind)+" seq "+std::to_string(seq));
    }
    Bytes spi(unsigned reg,unsigned n){
        Bytes out; d.cs=0;run(24);
        for(unsigned i=0;i<n;i++){unsigned b=i?0:reg,x=0;
            for(unsigned m=128;m;m>>=1){d.mosi=bool(b&m);run(6);x=(x<<1)|d.miso;d.sclk=1;run(6);d.sclk=0;}
            out.push_back(x);
        }
        d.cs=1;run(40);return out;
    }
    Bytes axes(unsigned id){Bytes a;for(unsigned j=0;j<12;j++)a.push_back((29*id+j)&255);return a;}
    void imu(unsigned id){
        Bytes b;add(b,id*2,4);add(b,98765,4);auto a=axes(id);b.insert(b.end(),a.begin(),a.end());send(5,id,b);
    }
    void check(){
        require(spi(0x80,3)[2]==0x24&&spi(0x83,3)[2]==0,"independent pre-session BMI startup");
        send(1,51);run(50000);auto s=get(0x81,51);require(s.size()==44&&val(s,4,2)==7&&val(s,6,2)==500&&val(s,10,2)==0,"capability reply");
        Bytes rc;for(unsigned i=0;i<26;i++)rc.push_back(5*i+16);
        send(6,18,rc);run(90000);auto r=get(0x84,18);require(Bytes(r.begin()+4,r.end())==rc&&radio.bytes==rc,"independent UART1 octets before GO");
        Bytes shortFrame={0xc8,4,0x14,0,0,0x12};send(6,19,shortFrame);run(60000);
        r=get(0x84,19);require(Bytes(r.begin()+4,r.end())==shortFrame,"short CRSF capture changed length or bytes");
        for(unsigned i=1;i<=4;i++)imu(i);
        send(2,52);uint64_t go=ticks;run(50000);s=get(0x81,52);
        require(val(s,10,2)==1&&val(s,8,2)==4,"GO/queue acknowledgement");
        for(unsigned i=1;i<=4;i++){
            uint64_t due=go+96000*i+400;if(ticks<due)run(due-ticks);
            require(spi(0x83,3)[2]==0xc0,"paced data ready");
            if(i==2){d.spiDisabled=1;auto silent=spi(0x8c,16);for(auto v:silent)require(v==0,"disabled SPI drove MISO");d.spiDisabled=0;run(24);}
            auto response=spi(0x8c,16);auto a=axes(i);
            for(unsigned j=0;j<12;j++)require(response[j+2]==a[j],"SPI sensor sequence");
            require(spi(0x83,3)[2]==0,"sample replayed without new tick");
            run(43000);auto e=get(0x82,i);require(e.size()==19&&Bytes(e.begin()+6,e.begin()+18)==a,"actual SPI evidence");
        }
        run(48*12500);send(4,53);run(50000);s=get(0x81,53);
        require(val(s,16,4)==4&&val(s,20,4)==4&&val(s,24,4)>0&&val(s,28,4)==0,"read/underflow counters");
        parse();bool full=false,swapped=false;for(auto &r:frames)if(r.kind==0x83&&val(r.body,10,2)==511){
            full=true;require(val(r.body,8,2)==511,"physical nine enables");
            for(unsigned i=0;i<9;i++){size_t at=12+5*i;require(val(r.body,at,2)==1000+87*i&&val(r.body,at+2,2)==4000&&r.body.at(at+4)==0,"independent PWM width, period or skew");}
            swapped=val(r.body,12,2)!=1087;
        }require(full&&swapped,"swapped channel negative control");
        mask=510;run(48*15000);parse();bool partial=false;for(auto &r:frames)if(r.kind==0x83&&val(r.body,10,2)==510){
            partial=true;require(val(r.body,8,2)==510&&val(r.body,12,2)==0&&val(r.body,17,2)==1087,"partial mask evidence");
        }require(partial,"channel zero disabled broke active capture");
        mask=0;run(48*6000);parse();bool idle=false;for(auto &r:frames)if(r.kind==0x83&&val(r.body,8,2)==0&&val(r.body,10,2)==0)idle=true;
        require(idle,"all-disabled observation");
        send(3,54);run(60000);require(!(val(get(0x81,54),10,2)&1),"STOP failed");
        send(1,55);run(60000);for(unsigned i=1;i<=17;i++)imu(i);send(4,56);run(60000);
        s=get(0x81,56);require(val(s,8,2)==16&&(val(s,10,2)&4),"bounded FIFO overflow not reported");
        send(4,57,{},true);send(4,58);run(60000);require(val(get(0x81,58),32,4)==1,"bad CRC not counted");
        send(2,59);run(48*6000);send(4,60);run(50000);require(val(get(0x81,60),28,4)>0,"unread sample not counted");
        connected=false;send(6,100,rc);run(115000);parse();for(auto &r:frames)require(!(r.kind==0x84&&r.seq==100),"RC evidence fabricated without physical return");
        send(4,101);run(65000);require(val(get(0x81,101),10,2)&64,"disconnected RC observation not reported");
        send(3,102);get(0x81,102);send(1,103);get(0x81,103);imu(91);imu(92);
        d.up=0;run(64);d.up=1;run(256);send(1,104);s=get(0x81,104);
        require(val(s,8,2)==0&&val(s,10,2)==0&&spi(0x83,3)[2]==0,"stale FIFO contents after board supply reset");
        std::puts("PASS streaming pin-level endpoint: disarmed startup, real 500 Hz sample releases, 4 MHz SPI, UART1 measured bytes, nine 250 Hz PWM channels, OE, stale/CRC/overflow/disconnect negatives");
    }
};
int main(int argc,char **argv){try{Test t;t.check();if(argc==2){
    auto file=std::fopen(argv[1],"wb");require(file,"open captured wire");
    require(std::fwrite(t.host.bytes.data(),1,t.parsed,file)==t.parsed,"write captured wire");std::fclose(file);
}return 0;}catch(const std::exception &e){std::fprintf(stderr,"%s\n",e.what());return 1;}}
