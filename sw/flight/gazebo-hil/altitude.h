/* Bench-only local vertical channel. Distances, speeds and acceleration use Q16 SI units. */
enum altitude_mode { ALT_MANUAL, ALT_HOLD, ALT_TAKEOVER, ALT_COAST, ALT_REJECTED };
static struct {
    int32_t datum, datum_sum;
    unsigned datum_count, have_count, counter, observation, new_edge, low_mode, saturated;
    unsigned pressure_expired, takeover, needs_pad, pad_samples, scheduled;
    int32_t pad_first;
    uint32_t sample_time, counter_time, control_time, next_control;
    num measured, z, v, bias, target, rate, trim, thrust;
} alt;
/* MCU telemetry for a debugger or native observation; no actuator carries metadata. */
volatile unsigned alt_mode;
volatile num alt_target_m, alt_estimate_m, alt_command;

static unsigned altitude_active(void) {
    return alt_mode==ALT_HOLD || alt_mode==ALT_TAKEOVER || alt_mode==ALT_COAST;
}

static void altitude_disarmed(void) {
    if (armed) { alt.needs_pad=1; alt.pad_samples=0; alt.observation=0; }
    alt_mode=ALT_MANUAL;
    alt.new_edge=alt.low_mode=alt.saturated=0;
    alt.pressure_expired=alt.takeover=alt.scheduled=0;
    alt.rate=0;
}

static void accept_pressure_counter(unsigned counter, uint32_t stamp) {
    alt.have_count=1; alt.counter=counter; alt.counter_time=stamp;
}

static int on_quiet_pad(uint32_t stamp) {
    return !armed && stick[4]<600 && stick[2]<=240 && stamp-imu_stamp<6000 &&
           input.accel[2]>=1850 && input.accel[2]<=2250 &&
           input.accel[0]>=-180 && input.accel[0]<=180 && input.accel[1]>=-180 && input.accel[1]<=180 &&
           input.gyro[0]>=-180 && input.gyro[0]<=180 && input.gyro[1]>=-180 && input.gyro[1]<=180;
}

static void altitude_receiver(uint32_t stamp) {
    if (altitude_active() && stamp-alt.sample_time>=300000) alt.pressure_expired=1;
    if (stick[5]<600) {
        alt.low_mode=1;
        alt.new_edge=0;
        if (alt_mode==ALT_REJECTED) alt_mode=ALT_MANUAL;
    } else if (stick[5]>1400 && alt.low_mode) {
        alt.new_edge=armed;
        alt.low_mode=0;
    }
#ifdef GAZEBO_VTOL
    if (stick[7]!=0x5a5 && stick[7]!=0x5a6 && stick[7]!=0x5a7) return;
#else
    if (stick[7]!=0x5a5) return;
#endif
    unsigned counter=stick[10];
    unsigned advance=(counter-alt.counter)&2047u;
    if (alt.have_count) {
        uint32_t age=stamp-alt.counter_time;
        /* The source is 50 Hz. Allow transport jitter and lost observations up to 100 Hz.
         * A fresh pad calibration can start a new sequence epoch after a long outage. */
        if (!advance || (!(alt.needs_pad && !armed && age>=300000) &&
                         (advance>=1024 || advance>2+age/10000))) return;
    }
    int32_t pressure=stick[8]+2048*(int32_t)stick[9]; /* Pa times 16 */
    if (pressure<90000*16 || pressure>110000*16) return;
    if (alt.datum_count<4) {
        if (!on_quiet_pad(stamp)) { alt.datum_count=0; alt.datum_sum=0; return; }
        if (alt.datum_count && (pressure<alt.datum-16 || pressure>alt.datum+16)) {
            alt.datum_count=0; alt.datum_sum=0;
        }
        alt.datum_sum+=pressure;
        alt.datum=alt.datum_sum/(int32_t)++alt.datum_count;
        accept_pressure_counter(counter,stamp);
        if (alt.datum_count<4) return;
    }
    /* Locally 1/(1.225 kg/m^3 * 9.80665 m/s^2) = 0.08324 m/Pa.
     * 341 is that gain in Q16 per 1/16 Pa. This bench uses a sea-level atmosphere. */
    int32_t delta=alt.datum-pressure;
#ifdef GAZEBO_VTOL
    if (delta < -3900 || delta > 85000) return; /* up to ~440 m AGL for hilly valley flight */
#else
    if (delta < -3900 || delta > 3900) return; /* local envelope approximately +/-20 m */
#endif
    num z=delta*341;
    if (alt.needs_pad) {
        /* Preserve the original pad pressure. An in-air interruption cannot redefine zero.
         * Only an explicitly disarmed, upright, quiet vehicle back near its pad can reseed. */
        if (!on_quiet_pad(stamp) || delta < -48 || delta > 48) {
            alt.pad_samples=0; return;
        }
        if (!alt.pad_samples || pressure<alt.pad_first-8 || pressure>alt.pad_first+8) {
            alt.pad_first=pressure; alt.pad_samples=0;
        }
        accept_pressure_counter(counter,stamp);
        if (++alt.pad_samples<4) return;
        alt.z=z; alt.v=alt.bias=alt.rate=0; alt.needs_pad=0;
    }
#ifdef GAZEBO_VTOL
    num gate = vtol_active_flag ? N(6) : N(.85);
    if (z-alt.z>gate || z-alt.z < -gate) return;
#else
    if (z-alt.z>N(.85) || z-alt.z < -N(.85)) return;
#endif
    accept_pressure_counter(counter,stamp);
    alt.measured=z; alt.observation=1; alt.sample_time=stamp;
}

static int altitude_supervise(uint32_t stamp) {
    if (!altitude_active()) return 0;
#ifndef GAZEBO_POSITION
    if (stick[5]<600) {
        alt.takeover=1;
        int throttle=CLAMP((int)stick[2]-RC_LOW,0,RC_HIGH-RC_LOW);
        num manual=(throttle*N(.980665))/820;
        if (manual>=alt.thrust-N(.055) && manual<=alt.thrust+N(.055)) {
            alt_mode=ALT_MANUAL; alt_command=manual; return 0;
        }
    } else if (stick[5]>1400) alt.takeover=0;
#endif
    uint32_t age=stamp-alt.sample_time;
    if (alt.pressure_expired || age>=300000) return 1;
    if (age>80000) { alt_mode=ALT_COAST; alt.rate=0; }
    else alt_mode=alt.takeover ? ALT_TAKEOVER : ALT_HOLD;
    return 0;
}

static void altitude_control(uint32_t stamp) {
    num manual=input.thrust;
    if (alt.scheduled && (int32_t)(stamp-alt.next_control)<0) {
        if (altitude_active()) input.thrust=alt.thrust;
        return;
    }
    if (!alt.scheduled || stamp-alt.next_control>=10000) alt.next_control=stamp;
    alt.scheduled=1; alt.next_control+=10000;
    uint32_t elapsed=stamp-alt.control_time;
    alt.control_time=stamp;
    /* The disarmed main loop has no 100 Hz timer. Never integrate dormant time. */
    if (elapsed>30000) elapsed=10000;
    num dt=(num)((elapsed*4295u)>>16); /* microseconds to Q16 seconds, 4295 ~ 2^32/1e6 */
    num q[4];
    for (unsigned i=0;i<4;++i) q[i]=QTON(controller.q[i]);
    num rx=2*(MUL(q[1],q[3])-MUL(q[0],q[2]));
    num ry=2*(MUL(q[2],q[3])+MUL(q[0],q[1]));
    num rz=N(1)-2*(MUL(q[1],q[1])+MUL(q[2],q[2]));
    int32_t counts=(int32_t)((P64(rx,input.accel[0])+P64(ry,input.accel[1])+P64(rz,input.accel[2]))>>16);
#ifdef GAZEBO_VTOL
    num acc_lim = vtol_active_flag ? N(40) : N(18);
    num v_lim = vtol_active_flag ? N(40) : N(6);
    num acceleration=CLAMP((counts-2048)*314,-acc_lim,acc_lim); /* 9.80665 * 65536 / 2048 */
    alt.z=CLAMP(alt.z+MUL(alt.v,dt),-N(22),N(450));
    alt.v=CLAMP(alt.v+MUL(acceleration-alt.bias,dt),-v_lim,v_lim);
#else
    num acceleration=CLAMP((counts-2048)*314,-N(18),N(18)); /* 9.80665 * 65536 / 2048 */
    alt.z=CLAMP(alt.z+MUL(alt.v,dt),-N(22),N(22));
    alt.v=CLAMP(alt.v+MUL(acceleration-alt.bias,dt),-N(6),N(6));
#endif
    if (alt.observation) {
        num innovation=alt.measured-alt.z;
        alt.z+=MUL(N(.22),innovation);
        alt.v+=MUL(N(1.1),innovation);
        alt.bias=CLAMP(alt.bias-MUL(N(.02),innovation),-N(.45),N(.45));
        alt.observation=0;
    }
    alt_estimate_m=alt.z;
    uint32_t age=stamp-alt.sample_time;
    int centered=stick[6]>=912 && stick[6]<=1072;
    int upright=rz>=N(.92) && counts>1024 && counts<3072;
    int settled=input.gyro[0]>=-600 && input.gyro[0]<=600 && input.gyro[1]>=-600 && input.gyro[1]<=600;
#ifdef GAZEBO_POSITION
    if (nav.launch) {
        nav.launch=0;
        if (armed && !nav.flying && stick[6]>1072 && !alt.needs_pad &&
            alt.datum_count==4 && age<=80000 && position_healthy(stamp) && upright && settled) {
            nav.flying=1; alt.target=alt.z; alt.rate=0; alt.thrust=0;
            alt.trim=N(.980665); alt_mode=ALT_HOLD; alt.takeover=alt.pressure_expired=0;
        }
    }
    /* A sustained descent at the original pad can end powered flight.
     * Releasing the stick above the pad continues altitude hold. */
    /* LT initiates touchdown on the flat bench pad. Centering LT while the
     * vehicle is settling may finish the dwell; a climb cancels it. */
    int landing_requested=stick[6]<912 || (nav.landing_since && centered);
    if (nav.flying && landing_requested && alt.z<N(.075) && alt.target<N(.015) &&
        alt.v>N(-.20) && alt.v<N(.20) && upright && age<=80000) {
        if (!nav.landing_since) nav.landing_since=stamp;
        if (stamp-nav.landing_since>=350000) {
            position_disarm(); alt_mode=ALT_MANUAL; alt.rate=0; alt.thrust=0;
        }
    } else nav.landing_since=0;
#else
    if (alt.new_edge) {
        alt.new_edge=0;
        if (!altitude_active()) {
            if (!alt.needs_pad && alt.datum_count==4 && age<=80000 && centered && upright && settled &&
                alt.z>=N(.35) && alt.v>=-N(1.5) && alt.v<=N(1.5) && manual>=N(.55)) {
                alt.target=alt.z; alt.rate=0; alt.thrust=manual;
                alt.trim=MUL(manual,rz); alt_mode=ALT_HOLD; alt.takeover=alt.pressure_expired=0;
                alt_target_m=alt.target; alt_command=manual;
                return;
            }
            alt_mode=ALT_REJECTED;
        }
    }
#endif
    if (!altitude_active()) { alt_command=manual; return; }
    if (alt_mode==ALT_COAST) { input.thrust=alt.thrust; return; }
    num demanded=(alt_mode==ALT_HOLD && !centered) ?
        CLAMP(((int)stick[6]-RC_MID)*80,-N(1),N(1)) : 0;
    alt.rate+=CLAMP(demanded-alt.rate,-dt,dt); /* maximum 1 m/s^2 */
#ifdef GAZEBO_VTOL
    alt.target=CLAMP(alt.target+MUL(alt.rate,dt),0,N(410));
#elif defined(GAZEBO_POSITION)
    /* A target below the simulated pad would have to unwind before the
     * next climb could build lift following a long descent at ground level. */
    alt.target=CLAMP(alt.target+MUL(alt.rate,dt),0,N(19));
#else
    alt.target=CLAMP(alt.target+MUL(alt.rate,dt),-N(19),N(19));
#endif
    num desired_v=CLAMP(alt.rate+MUL(N(1.5),alt.target-alt.z),-N(1.6),N(1.6));
    num error=desired_v-alt.v;
    num vertical=alt.trim+MUL(N(.38),error);
    num tilt=CLAMP(rz,N(.80),N(1));
    num limited=CLAMP(vertical,N(.43),MUL(N(1.60),tilt));
    if (!alt.saturated && upright && alt.z>N(.20) &&
        (limited==vertical || (limited<vertical && error<0) || (limited>vertical && error>0)))
        alt.trim=CLAMP(alt.trim+MUL(MUL(N(.14),error),dt),N(.60),N(1.38));
    num thrust=(num)(((uint32_t)limited<<14)/(uint32_t)(tilt>>2));
    alt.thrust+=CLAMP(thrust-alt.thrust,-N(.030),N(.030));
    input.thrust=alt.thrust;
    alt_target_m=alt.target; alt_command=alt.thrust;
}
