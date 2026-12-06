/* Assisted bench flight, ENU measurements with FLU attitude and body-relative pilot requests. */
static struct {
    num pos[2], vel[2], anchor[2], slew[2], integral[2];
    num roll_half,pitch_half;
#ifdef GAZEBO_VTOL
    num yaw_rate;
#endif
    uint32_t time,control_time;
    unsigned token, samples, tracking, moving, flying, climb_ready, launch, limited;
    uint32_t landing_since;
} nav;

static int position_centered(unsigned v) { return v>=912 && v<=1072; }

static void forget_horizontal(void) {
    nav.tracking=nav.moving=0;
    for (unsigned i=0;i<2;++i) nav.slew[i]=nav.integral[i]=0;
}

static void position_disarm(void) {
    nav.flying=nav.climb_ready=nav.launch=nav.landing_since=nav.limited=0;
    nav.roll_half=nav.pitch_half=0;
#ifdef GAZEBO_VTOL
    nav.yaw_rate=0;
#endif
    forget_horizontal();
}

static int position_healthy(uint32_t stamp) {
    return nav.samples>=2 && stamp-nav.time<=300000;
}

static void position_receiver(uint32_t stamp) {
    if (armed && !nav.flying) {
        if (position_centered(stick[6])) { nav.climb_ready=1; nav.launch=0; }
        else if (stick[6]>1072 && nav.climb_ready) { nav.launch=1; nav.climb_ready=0; }
        else if (stick[6]<912) nav.climb_ready=nav.launch=0;
    }
    unsigned token=stick[15];
    if (!token) { nav.samples=0; forget_horizontal(); return; }
    if (token==nav.token) return;
    uint32_t age=stamp-nav.time;
    if (nav.samples && age>300000) { nav.samples=0; forget_horizontal(); }
    if (nav.samples) {
        unsigned advance=token>nav.token ? token-nav.token : token+2047-nav.token;
        if (advance>2+age/70000) return;
    }
    num p[2],v[2];
    for (unsigned i=0;i<2;++i) {
        unsigned coord=stick[11+i],speed=stick[13+i];
#ifdef GAZEBO_VTOL
        unsigned wide=stick[7]==0x5a6;
        unsigned ext=stick[7]==0x5a7;
        if (ext) {
            if (coord<24 || coord>2024 || !speed || speed==2047) return;
            p[i]=((int)coord-1024)*262144; /* 4 m Q16 (+-4000 m) */
            v[i]=((int)speed-1024)*3277;   /* 0.05 m/s Q16 (+-51 m/s) */
        } else if (wide) {
            if (coord<24 || coord>2024 || !speed || speed==2047) return;
            p[i]=((int)coord-1024)*65536;
            v[i]=((int)speed-1024)*1638;
        } else if (stick[7]!=0x5a5) return;
        else
#endif
        {
        if (!coord || coord==2047 || speed<424 || speed>1624) return;
        p[i]=((int)coord-1024)*2621; /* metre Q16 per 0.04 m */
        v[i]=((int)speed-1024)*655;  /* m/s Q16 per 0.01 m/s */
        }
        if (nav.samples) {
            num dt=(num)((age*4295u)>>16);
            num innovation=p[i]-nav.pos[i]-MUL(nav.vel[i],dt);
            num limit=N(.70);
#ifdef GAZEBO_VTOL
            if (ext) limit=N(5.5);
            else if (wide) limit=N(1.75);
#endif
            if (innovation>limit || innovation< -limit) return;
#ifdef GAZEBO_VTOL
            if (ext) {
                num predicted=nav.pos[i]+MUL((nav.vel[i]+v[i])/2,dt);
                p[i]=CLAMP(predicted,p[i]-N(2.),p[i]+N(2.));
            } else if (wide) {
                /* A metre-rounded absolute coordinate specifies an interval.
                 * Integrate the two genuine velocity fixes between reports and
                 * constrain the result to that interval rather than jumping a metre. */
                num predicted=nav.pos[i]+MUL((nav.vel[i]+v[i])/2,dt);
                p[i]=CLAMP(predicted,p[i]-N(.5),p[i]+N(.5));
            }
#endif
        }
    }
    for (unsigned i=0;i<2;++i) { nav.pos[i]=p[i]; nav.vel[i]=v[i]; }
    nav.token=token; nav.time=stamp;
    if (nav.samples<2) ++nav.samples;
}

static num position_stick(unsigned value) {
    if (position_centered(value)) return 0;
    return CLAMP(((int)value-RC_MID)*80,-N(1),N(1));
}

static void position_control(uint32_t stamp) {
    uint32_t elapsed=stamp-nav.control_time;
    if (elapsed<20000) return;
    nav.control_time=stamp;
    num dt=(num)((CLAMP(elapsed,2000u,30000u)*4295u)>>16);
    num roll=0,pitch=0;
    if (nav.flying && position_healthy(stamp)) {
        num qx=QTON(controller.q[1]),qy=QTON(controller.q[2]),qz=QTON(controller.q[3]),qw=QTON(controller.q[0]);
        num c=N(1)-2*(MUL(qy,qy)+MUL(qz,qz)),s=2*(MUL(qx,qy)+MUL(qw,qz));
        num right=position_stick(stick[0]),forward=position_stick(stick[1]);
        /* Unit disk at diagonal sticks. max + 3/8 min bounds Euclidean norm closely. */
        num ar=right<0?-right:right,af=forward<0?-forward:forward;
        num length=ar>af ? ar+3*af/8 : af+3*ar/8;
        if (length>N(1)) { right=(right*16384)/(length>>2); forward=(forward*16384)/(length>>2); }
#ifdef GAZEBO_VTOL
        /* Preserve the original response through half stick. Spend the upper
         * half of travel on 0.5 to 1.5 m/s, in the requested direction. */
        num boost=CLAMP(length-N(.5),0,N(.5));
        forward+=MUL(forward,boost);
        right+=MUL(right,boost);
#endif
        num desire[2]={MUL(c,forward)+MUL(s,right), MUL(s,forward)-MUL(c,right)};
        int moving=right || forward;
        num age=(num)(((stamp-nav.time)*4295u)>>16);
        num acc[2];
        for (unsigned i=0;i<2;++i) {
            num here=nav.pos[i]+MUL(nav.vel[i],age);
            if (!nav.tracking) { nav.anchor[i]=here; nav.slew[i]=nav.vel[i]; }
            else if (!moving && nav.moving) {
                /* Drift through actuator/estimator lag, then shed speed under the
                 * 1 m/s² command slew. The 60 ms bench measured ~1 m at 1 m/s. */
                num speed=nav.vel[i]<0 ? -nav.vel[i] : nav.vel[i];
                num stop_time=N(.50)+MUL(CLAMP(speed,0,N(1.5)),N(.50));
                nav.anchor[i]=here+MUL(nav.vel[i],stop_time);
            }
            if (!moving) desire[i]=CLAMP(MUL(nav.anchor[i]-here,N(.65)),-N(.8),N(.8));
            /* Back off outward commands before exhausting the signed GNSS field.
             * The outer 2.9 m are reserve for braking and disturbed flight. */
#ifdef GAZEBO_VTOL
            const num fence=N(3450);
            const num speed_limit=N(1.5);
#else
            const num fence=N(38);
            const num speed_limit=N(1);
#endif
            num low=CLAMP(MUL(-fence-here,N(.80)),-speed_limit,N(.8));
            num high=CLAMP(MUL(fence-here,N(.80)),-N(.8),speed_limit);
            desire[i]=CLAMP(desire[i],low,high);
            nav.slew[i]+=CLAMP(desire[i]-nav.slew[i],-dt,dt);
            num error=nav.slew[i]-nav.vel[i];
            num raw=MUL(error,N(1.7))+nav.integral[i];
            acc[i]=CLAMP(raw,-N(1.30),N(1.30));
            if (!nav.limited && raw==acc[i])
                nav.integral[i]=CLAMP(nav.integral[i]+MUL(MUL(error,N(.12)),dt),-N(.40),N(.40));
        }
        nav.moving=moving; nav.tracking=1;
        /* For small angles east/north acceleration = thrust tilt * gravity.
         * Positive roll accelerates body-right, positive FLU pitch accelerates forward. */
        roll=MUL(MUL(s,acc[0])-MUL(c,acc[1]),N(.5/9.80665));
        pitch=MUL(MUL(c,acc[0])+MUL(s,acc[1]),N(.5/9.80665));
    } else forget_horizontal();
    num limit=MUL(dt,N(.40));
    nav.roll_half+=CLAMP(roll-nav.roll_half,-limit,limit);
    nav.pitch_half+=CLAMP(pitch-nav.pitch_half,-limit,limit);
}

#ifdef GAZEBO_NATIVE_RT
static void position_native_trace(unsigned sequence, uint32_t stamp) {
    fprintf(stderr,"POS %u %u %u %u %d %d %d %d %d %d\n",sequence,stamp,nav.flying,
            nav.tracking,nav.anchor[0],nav.anchor[1],nav.slew[0],nav.slew[1],nav.roll_half,nav.pitch_half);
}
#endif
