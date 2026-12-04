// External receiver stimulus for the optional production-RTL timing trial.
// Accelerated sensor trajectories exercise bus/CPU load; Gazebo tests grade dynamics.
static void vtol_channels(Channels &ch,unsigned ms) {
    unsigned sample=2+20*(std::min(ms,2352u)/20);
    unsigned cm=std::min(sample>152?(sample-152)/2:0u,460u);
    unsigned p=1621200-(cm*192+50)/100;
    unsigned fix=ms/100;
    // Press below the altitude gate, then press again at safe height and in cruise.
    ch[2]=(ms>=352 && ms<1702) || ms>=2342 ? 1811 : 172;
    ch[5]=1760;  // Xbox Y-edge stream, including both saturated receiver bursts.
    ch[6]=ms>=152 && ms<502 ? 1500 : 992;
    ch[7]=fix>=18 ? 0x5a6 : 0x5a5;
    ch[8]=p&2047; ch[9]=p>>11; ch[10]=(sample/20+2020)&2047;
    ch[11]=fix>=18 ? 1024+(22*(fix-18)+5)/10 : 1024;
    ch[12]=1024; ch[13]=fix>=18 ? 1904 : 1024; ch[14]=1024;
    ch[15]=1+(fix+2041)%2047;
}

template<class Receiver> static void vtol_script(Receiver &r) {
    for(unsigned ms=2;ms<=2702;ms+=10) {
        unsigned roll=(ms>=802 && ms<1002)?1450:992;
        unsigned pitch=(ms>=1002 && ms<1182)?1450:992;
        if(ms>=2142 && ms<2302) {
            roll=ms<2222 ? 1648 : 336;
            pitch=ms<2222 ? 582 : 1402;
        }
        r.command(ms,roll,pitch,172,992,ms>=112,ms==582);
        if(ms==1952 || ms==2202) {
            for(unsigned k=1;k<=39;k++) {
                r.command(ms,roll,pitch,172,992,true);
                r.events.back().tick+=k*((26ULL*10*96000000+419999)/420000);
            }
            ms+=20;
        }
    }
}
