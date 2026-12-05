/* Optional external Gazebo bench profile. GNSS ground track is the only speed observation. */
void vtol_observe(const inputs_t *in,state_t *s);
static struct {
    unsigned active, request, high, valid, supported, phase, pilot_active, acro;
    uint32_t last, support_since, settled_since;
    float speed_ref, speed_i, course_x, course_y, last_speed, incidence_trim;
    float pitch_i, roll_i, tv_smooth;
    outputs_t out;
} wing;

/* On the Xbox link both transitions of CH3 mean one button press. An
 * absolute-mode receiver continues to use ordinary low/high switch levels. */
enum { XBOX_BUTTON_CHANNEL = 1760, XBOX_ACRO_CHANNEL = 1680, RETURN_RETRY_US = 3000000 };
static unsigned button_stream, pending_press;
static uint32_t pending_since;

/* Steady, level simulated trim, at 2 m/s increments. The two front figures
 * resolve per-motor thrust into horizontal and vertical microseconds above idle.
 * The remaining columns are rear increment, FLU pitch radians, common flap and
 * symmetric tail increments in us. Source: static force/moment balance of the
 * Gazebo bench mass, panels, fuselage and motors. No simulator state is read. */
typedef struct { float x,z,rear,pitch,flap,tail; } wing_trim;
static const wing_trim trim[]={
    {0,350,280,0,0,0},{19,350,279,-.007f,0,0},{40,348,275,-.014f,0,0},
    {65,340,262,-.028f,0,0},{92,321,229,-.049f,0,0},{113,289,178,-.070f,0,-18},
    {121,233,112,-.079f,36,-72},{120,150,54,-.087f,72,-198},
    {119,56,37,-.087f,108,-360},{129,19,33,-.074f,108,-360},
    {137,0,0,-.0587f,108,-291},{154,0,0,-.0401f,108,-232},
    {174,0,0,-.0260f,108,-188}
};

static float bound(float x,float lo,float hi) { return x<lo?lo:x>hi?hi:x; }
static float expo(float x,float k) { return x*((1.f-k)+k*x*x); }
static float from_q16(num x) { return x*(1.f/65536.f); }
static void vtol_disarm(void) {
    button_stream=pending_press=0;
    wing.active=wing.request=wing.valid=wing.high=wing.acro=0;
    wing.supported=wing.support_since=wing.pilot_active=0;
    wing.settled_since=wing.phase=0;
    wing.pitch_i=wing.roll_i=wing.tv_smooth=0;
    vtol_active_flag=0;
    controller.p.mah_kp=N(.06);
}

static void vtol_receiver(uint32_t stamp) {
    unsigned buttons=stick[5]==XBOX_BUTTON_CHANNEL || stick[5]==XBOX_ACRO_CHANNEL;
    if (stick[2]>=600 && stick[2]<=1400) { pending_press=0; return; }
    unsigned high=stick[2]>1400;
    if (buttons!=button_stream) {
        button_stream=buttons; wing.high=high; pending_press=0;
        return;
    }
    if (buttons) {
        unsigned pressed=high!=wing.high;
        wing.high=high;
        if (!armed || stick[4]<600 || cut) { pending_press=0; return; }
        if (pressed && (wing.request || pending_press)) {
            wing.request=pending_press=0; return;
        }
        if (!pressed && !pending_press) return;
    } else {
        if (!high) { wing.request=wing.high=0; return; }
        if (wing.high) return;
        wing.high=1;
    }
    if (!armed || !nav.flying || !position_healthy(stamp) || alt.z<N(3) ||
        stamp-alt.sample_time>80000 || alt_mode!=ALT_HOLD) {
        pending_press=0; return;
    }
    if (pending_press && stamp-pending_since>=RETURN_RETRY_US) {
        pending_press=0; return;
    }
    if (wing.active) {
        /* A press just before the return settles gets a short, cancellable
         * retry. Never carry a request from the ground or through sensor loss. */
        if (buttons && !pending_press && wing.speed_ref<3.f &&
            __builtin_fabsf(wing.last_speed)<3.f) {
            pending_press=1; pending_since=stamp;
        }
        return;
    }
    pending_press=0;
    num wx=QTON(heading_w), wz=QTON(heading_z);
    num qw=QTON(controller.q[0]),qx=QTON(controller.q[1]);
    num qy=QTON(controller.q[2]),qz=QTON(controller.q[3]);
    num hx=N(1)-2*MUL(wz,wz),hy=2*MUL(wx,wz);
    num observed_x=N(1)-2*(MUL(qy,qy)+MUL(qz,qz));
    num observed_y=2*(MUL(qx,qy)+MUL(qw,qz));
    if (N(1)-2*(MUL(qx,qx)+MUL(qy,qy))<N(.94) ||
        MUL(hx,observed_x)+MUL(hy,observed_y)<N(.90) ||
        alt.v>N(.75) || alt.v< -N(.75) ||
        input.gyro[0]>375 || input.gyro[0]<-375 ||
        input.gyro[1]>375 || input.gyro[1]<-375 ||
        input.gyro[2]>420 || input.gyro[2]<-420) return;
    wing.course_x=from_q16(hx);
    wing.course_y=from_q16(hy);
    if (__builtin_fabsf(from_q16(nav.pos[0])+wing.course_x*190)>970 ||
        __builtin_fabsf(from_q16(nav.pos[1])+wing.course_y*190)>970) return;
    wing.request=wing.active=1; wing.valid=0;
    wing.acro=stick[5]==XBOX_ACRO_CHANNEL;
    vtol_active_flag=1;
    wing.supported=wing.support_since=0;
    wing.settled_since=wing.phase=0;
    wing.pitch_i=wing.roll_i=wing.tv_smooth=0;
    /* During sustained longitudinal acceleration the IMU observes specific force.
     * The simulator's bias-free gyro can propagate the established attitude. */
    controller.p.mah_kp=0;
    wing.speed_ref=wing.speed_i=0; wing.last=stamp-(wing.acro?10000u:20000u);
    wing.incidence_trim=0;
    wing.last_speed=0;
    forget_horizontal();
}

/* First-quadrant rotor-vector angle scaled to the 1000 us hinge excursion. */
static float hinge(float x,float z) {
    if (x<.001f && z<.001f) return 0;
    float r=x>z ? z/x : x/z;
    float angle=r*(500.f+175.f*(1.f-r));
    return x>z ? 1000.f-angle : angle;
}

static uint16_t motor_count(float delta) {
    return (uint16_t)(48.5f+1.999f*bound(delta,0,1000));
}

/* Each of the three 50 Hz stages occupies a distinct 2 ms control release.
 * Only the final stage publishes. The sensor and emergency supervisors run
 * on every release, including the intervening frames. */
static struct {
    float dt,u,u_body,ax,speed,wx,wz,rear,pitch_trim,flap,tail;
    float pitch,pitch_sp,gy,share,rm,ym,az,pm;
    float bank_command, pitch_command;
    float roll_us, pitch_us, yaw_us, flap_us, tv_us, front_x;
    unsigned acro_fw, acro_early, recovering;
} guidance;

static void vtol_speed(uint32_t stamp) {
    uint32_t period=wing.acro ? 10000u : 20000u;
    if (stamp-wing.last<period) return;
    float dt=bound((stamp-wing.last)*1.e-6f,wing.acro?.006f:.016f,.032f);
    wing.last=stamp;
    int fresh=position_healthy(stamp);
    float vx=from_q16(nav.vel[0]), vy=from_q16(nav.vel[1]), vz=from_q16(alt.v);
    float qw=controller.q[0]*(1.f/1073741824.f), qx=controller.q[1]*(1.f/1073741824.f);
    float qy=controller.q[2]*(1.f/1073741824.f), qz=controller.q[3]*(1.f/1073741824.f);
    float bx_x=1-2*(qy*qy+qz*qz), bx_y=2*(qx*qy+qw*qz), bx_z=2*(qx*qz-qw*qy);
    float bz_z=1-2*(qx*qx+qy*qy);
    float u_body=vx*bx_x+vy*bx_y+vz*bx_z;
    float u=vx*wing.course_x+vy*wing.course_y;
    if (wing.acro) {
        if (fresh) wing.last_speed=wing.request ? u_body : u;
        else if (wing.supported && wing.request && wing.last_speed>=20.f) {
            /* Sustained high-speed flight (>25.5 m/s wide-GNSS ceiling):
             * keep flying aerobatics with conservative high-speed gain scaling
             * instead of aborting to hover. */
            u_body=u=wing.last_speed<34.f ? 34.f : wing.last_speed;
        } else {
            wing.last_speed=bound(wing.last_speed-1.6f*dt,0,35);
            u_body=u=wing.last_speed;
        }
        int gnss_lost=!fresh && (!wing.supported || wing.last_speed<20.f);
        if (gnss_lost || alt.z>N(260) ||
            __builtin_fabsf(from_q16(nav.pos[0])+120*bx_x)>995 ||
            __builtin_fabsf(from_q16(nav.pos[1])+120*bx_y)>995) wing.request=0;
        guidance.recovering=0;
        if (!wing.request && (wing.supported || wing.pilot_active)) {
            if ((bz_z<.75f || __builtin_fabsf(bx_z)>.45f) && u_body>10.f) {
                guidance.recovering=1;
            } else {
                float hnorm=__builtin_sqrtf(bx_x*bx_x+bx_y*bx_y);
                if (hnorm>.2f) { wing.course_x=bx_x/hnorm; wing.course_y=bx_y/hnorm; }
                u=vx*wing.course_x+vy*wing.course_y;
                alt.target=CLAMP(alt.z,N(1.5),N(250)); alt.rate=0;
                wing.speed_ref=bound(u,0.f,22.f);
                wing.supported=wing.support_since=wing.pilot_active=0;
                wing.pitch_i=wing.roll_i=wing.tv_smooth=0;
            }
        }
        float end=wing.request ? 22.f : 0.f;
        float braking_limit=bound(.45f+1.1f*wing.speed_ref,.45f,3.2f);
        float accel_limit=wing.request ? 4.2f : 1.75f;
        float slew=bound((end-wing.speed_ref)/dt,-braking_limit,accel_limit);
        wing.speed_ref+=slew*dt;
        float speed_meas=wing.request ? u_body : u;
        float err=wing.speed_ref-speed_meas;
        wing.speed_i=bound(wing.speed_i+.18f*dt*err,-.6f,.6f);
        float ax=bound(slew+1.05f*err+wing.speed_i,-3.f,5.f);
        float speed=bound(speed_meas,0,23.99f);
        unsigned i=(unsigned)(speed*.5f);
        float f=speed*.5f-i;
#define TRIM(field) (trim[i].field+f*(trim[i+1].field-trim[i].field))
        guidance.wx=TRIM(x); guidance.wz=TRIM(z); guidance.rear=TRIM(rear);
        guidance.pitch_trim=TRIM(pitch); guidance.flap=TRIM(flap); guidance.tail=TRIM(tail);
#undef TRIM
        guidance.dt=dt; guidance.u=u; guidance.u_body=u_body; guidance.ax=ax; guidance.speed=speed;
        wing.phase=1;
        return;
    }
    if (fresh) wing.last_speed=u;
    else {
        /* Land the conversion schedule back at vertical pods in bounded time
         * after GNSS loss. The last groundspeed cannot certify wing lift. */
        wing.last_speed=bound(wing.last_speed-1.6f*dt,0,24);
        u=wing.last_speed;
    }
    if (!fresh || alt.z<N(1.5) ||
        __builtin_fabsf(from_q16(nav.pos[0])+190*wing.course_x)>995 ||
        __builtin_fabsf(from_q16(nav.pos[1])+190*wing.course_y)>995) wing.request=0;
    float end=wing.request?22.f:0.f;
    /* Taper the final braking acceleration before zero speed. A hard ramp
     * ending at 1.6 m/s² leaves the craft pitched about nine degrees nose up. */
    float braking_limit=bound(.30f+.68f*wing.speed_ref,.30f,1.6f);
    float slew=bound((end-wing.speed_ref)/dt,-braking_limit,1.75f);
    wing.speed_ref+=slew*dt;
    float err=wing.speed_ref-u;
    wing.speed_i=bound(wing.speed_i+.18f*dt*err,-.6f,.6f);
    float ax=bound(slew+1.05f*err+wing.speed_i,-3.f,3.f);
    float speed=bound(u,0,23.99f);
    unsigned i=(unsigned)(speed*.5f);
    float f=speed*.5f-i;
#define TRIM(field) (trim[i].field+f*(trim[i+1].field-trim[i].field))
    float wx=TRIM(x),wz=TRIM(z),rear=TRIM(rear),pitch_trim=TRIM(pitch);
    float flap=TRIM(flap),tail=TRIM(tail);
#undef TRIM
    guidance.dt=dt; guidance.u=u; guidance.u_body=u_body; guidance.ax=ax; guidance.speed=speed;
    guidance.wx=wx; guidance.wz=wz; guidance.rear=rear;
    guidance.pitch_trim=pitch_trim; guidance.flap=flap; guidance.tail=tail;
    guidance.acro_fw=guidance.acro_early=guidance.recovering=0;
    wing.phase=1;
}

static void vtol_attitude(uint32_t stamp) {
    float dt=guidance.dt,u=guidance.u,ax=guidance.ax,speed=guidance.speed;
    int fresh=position_healthy(stamp);
    float pitch_trim=guidance.pitch_trim;
    float qw=controller.q[0]*(1.f/1073741824.f),qx=controller.q[1]*(1.f/1073741824.f);
    float qy=controller.q[2]*(1.f/1073741824.f),qz=controller.q[3]*(1.f/1073741824.f);
    float pitch=2*(qw*qy-qx*qz),roll=2*(qw*qx+qy*qz);
    float cy=1-2*(qy*qy+qz*qz),sy=2*(qx*qy+qw*qz);
    float gx=.00106423f*input.gyro[0],gy=.00106423f*input.gyro[1],gz=.00106423f*input.gyro[2];
    float bx_z=2*(qx*qz-qw*qy), by_z=2*(qy*qz+qw*qx), bz_z=1-2*(qx*qx+qy*qy);
    guidance.acro_fw=guidance.acro_early=0;
    if (wing.acro) {
        float u_body=guidance.u_body;
        if (guidance.recovering) {
            /* Roll upright and level pitch using aero surfaces before starting
             * the hover-conversion deceleration. Works from inverted or vertical. */
            float roll_err=bz_z<0.f ? (by_z>=0.f ? -1.5f : 1.5f) : -by_z;
            float p_sp=bound(3.5f*roll_err,-4.f,4.f);
            float q_sp=bound(3.0f*bx_z,-2.5f,2.5f);
            float v_eff=bound(u_body,8.f,40.f), q_eff=v_eff*v_eff;
            guidance.roll_us=bound((20000.f*(p_sp-gx)+740.f*v_eff*p_sp)/q_eff,-450.f,450.f);
            guidance.pitch_us=bound(bound(-115000.f*bz_z/q_eff,-260.f,260.f)+(60000.f*(q_sp-gy))/q_eff,-450.f,450.f);
            guidance.yaw_us=bound((-120000.f*gz)/q_eff,-300.f,300.f);
            guidance.flap_us=bound(75.f*bz_z,-120.f,120.f);
            guidance.tv_us=0.f;
            guidance.front_x=bound(165.f+55.f*(18.f-u_body),80.f,700.f);
            guidance.ym=bound(-.6f*gz,-2.5f,2.5f);
            guidance.acro_fw=1;
            wing.phase=2;
            return;
        }
        if (wing.request) {
            float right=from_q16(position_stick(stick[0]));
            float stick_fwd=from_q16(position_stick(stick[1]));
            float yaw_cmd=from_q16(position_stick(stick[3]));
            float thr_cmd=from_q16(position_stick(stick[6]));
            int stick_moved=(right!=0.f || stick_fwd!=0.f || yaw_cmd!=0.f);
            if (!wing.supported) {
                int early_ok=position_healthy(stamp) && stamp-alt.sample_time<=80000;
                int fast_enough=early_ok && u_body>=17.5f;
                int maneuver_commit=early_ok && u_body>=15.5f &&
                                    (wing.pilot_active && (bz_z<.85f || __builtin_fabsf(bx_z)>.40f));
                if (maneuver_commit) wing.supported=1;
                else if (!fast_enough) wing.support_since=0;
                else if (!wing.support_since) wing.support_since=stamp;
                else if (stamp-wing.support_since>=100000) wing.supported=1;
                if (wing.supported) {
                    wing.pitch_i=0.f;
                    wing.roll_i=0.f;
                }
            }
            if (wing.supported) {
                /* Full unconstrained 3D aerobatic control: roll inverted, pull
                 * vertical, loops, rudder via LB/RB, throttle via RT/LT. With
                 * pitch stick centered, hold 1g normal trajectory in any 3D
                 * attitude (level upright, level inverted, or straight vertical)
                 * with overdamped gain scheduling up to 40+ m/s. */
                float p_cmd=expo(right,.40f);
                float q_cmd=expo(stick_fwd,.45f);
                float p_sp=4.2f*p_cmd;
                float q_sp=3.2f*q_cmd;
                float r_sp=1.8f*yaw_cmd;
                float v_eff=bound(u_body,8.f,42.f);
                if (stamp-nav.time>140000 && v_eff<32.f) v_eff=32.f;
                float q_eff=v_eff*v_eff;
                if (stick_fwd==0.f && u_body>=12.f) {
                    float az_body=9.80665f*from_q16(controller.acc_f[2]);
                    float az_sp=9.80665f*bz_z;
                    q_sp=-bound((3.5f/q_eff)*(az_sp-az_body),-.75f,.75f);
                }
                float p_err=p_sp-gx, q_err=q_sp-gy, r_err=r_sp-gz;
                wing.roll_i=bound(wing.roll_i+1.0f*dt*p_err,-.5f,.5f);
                wing.pitch_i=bound(wing.pitch_i+.50f*dt*q_err,-.75f,.75f);
                float tail_ff=bound(-115000.f*bz_z/q_eff,-260.f,260.f)+(q_cmd<0.f ? 320.f : 140.f)*q_cmd;
                guidance.roll_us=bound((16000.f*(p_err+wing.roll_i)+740.f*v_eff*p_sp)/q_eff,-450.f,450.f);
                guidance.pitch_us=bound(tail_ff+(30000.f*(q_err+wing.pitch_i))/q_eff,-450.f,450.f);
                guidance.yaw_us=bound((100000.f*r_err)/q_eff,-300.f,300.f);
                /* Smoothly slew front-pod pitch thrust vectoring so releasing
                 * full-back stick never slams the pods and excites pitch bounce. */
                float tv_target=q_cmd<0.f ? bound(-380.f*q_cmd+60.f*bound(-q_err,0.f,2.f),0.f,420.f) : 0.f;
                wing.tv_smooth+=bound(tv_target-wing.tv_smooth,-2200.f*dt,3500.f*dt);
                guidance.tv_us=wing.tv_smooth;
                /* Symmetric snap-flap: droops down for upright lift/pull-ups,
                 * reflexes up for inverted lift/push-overs, zero when vertical. */
                float raw_flap=bound(65.f*bz_z-110.f*q_cmd,-180.f,180.f);
                float max_flap=450.f-__builtin_fabsf(guidance.roll_us);
                guidance.flap_us=bound(raw_flap,-max_flap,max_flap);
                float target_v=22.f+2.5f*bound(thr_cmd,0.f,1.f);
                float base_x=bound(175.f+65.f*(target_v-u_body),60.f,920.f);
                if (q_cmd<-.25f) base_x=bound(base_x-220.f*q_cmd,base_x,920.f);
                if (thr_cmd>0.f) {
                    /* Full 50 N thrust when climbing or below 24.5 m/s; taper
                     * near the 25.5 m/s horizontal GNSS ceiling when level. */
                    float climb_allow=bound((bx_z-.15f)/.40f,0.f,1.f);
                    float max_x=bound(960.f-(1.f-climb_allow)*220.f*bound(u_body-22.5f,0.f,3.f),240.f,960.f);
                    guidance.front_x=base_x+thr_cmd*bound(max_x-base_x,0.f,960.f);
                } else if (thr_cmd<0.f) guidance.front_x=base_x*(1.f+thr_cmd);
                else guidance.front_x=base_x;
                guidance.ym=bound(.8f*r_err,-3.f,3.f);
                guidance.acro_fw=1;
                wing.pilot_active=1;
                wing.phase=2;
                return;
            }
            if (u_body>=11.0f && (wing.pilot_active || stick_moved)) {
                /* High-speed transition (11..17.5 m/s): full blended rate
                 * control with active snap-flap and strong nose-up authority. */
                wing.pilot_active=1;
                float p_cmd=expo(right,.40f);
                float q_cmd=expo(stick_fwd,.45f);
                float p_sp=4.2f*p_cmd;
                float q_sp=3.0f*q_cmd;
                float r_sp=1.8f*yaw_cmd;
                float wing_share=bound((u_body-7.f)/10.f,0.f,1.f);
                float v_eff=bound(u_body,11.f,42.f), q_eff=v_eff*v_eff;
                if (stick_fwd==0.f) {
                    float az_body=9.80665f*from_q16(controller.acc_f[2]);
                    float az_sp=9.80665f*bz_z;
                    q_sp=-bound(wing_share*(5.0f/q_eff)*(az_sp-az_body),-.9f,.9f);
                }
                guidance.share=wing_share;
                guidance.rm=.22f*9.f*(p_sp-gx);
                guidance.pm=.15f*10.f*(q_sp-gy);
                guidance.ym=.30f*6.f*(r_sp-gz);
                /* Give rotor lift boost when pulling up or pressing RT/LT during transition. */
                guidance.az=bound(2.5f*thr_cmd-2.5f*bound(q_cmd,-1.f,0.f),-3.f,3.5f);
                if (thr_cmd>0.f) guidance.ax=bound(guidance.ax+4.f*thr_cmd,-3.f,8.f);
                else if (thr_cmd<0.f) guidance.ax=bound(guidance.ax+3.f*thr_cmd,-3.f,5.f);
                float tail_ff=wing_share*(bound(-115000.f*bz_z/q_eff,-260.f,260.f)+(q_cmd<0.f ? 320.f : 140.f)*q_cmd);
                guidance.roll_us=bound(wing_share*(20000.f*(p_sp-gx)+740.f*v_eff*p_sp)/q_eff,-450.f,450.f);
                guidance.pitch_us=bound(tail_ff+wing_share*(50000.f*(q_sp-gy))/q_eff,-450.f,450.f);
                guidance.yaw_us=bound(wing_share*(120000.f*(r_sp-gz))/q_eff,-300.f,300.f);
                float raw_flap=bound(65.f*bz_z-110.f*q_cmd,-180.f,180.f);
                float max_flap=450.f-__builtin_fabsf(guidance.roll_us);
                guidance.flap_us=bound(raw_flap,-max_flap,max_flap);
                guidance.pitch=pitch; guidance.pitch_sp=pitch; guidance.gy=gy;
                guidance.acro_early=1;
                wing.phase=2;
                return;
            }
            /* Low-speed forward transition (0..11 m/s): immediate bank, pitch-trim,
             * yaw (LB/RB), and climb/altitude (RT/LT) authority with zero dead zone. */
            float bank_sp=.55f*right;
            float yaw_sp=1.2f*yaw_cmd-.45f*bank_sp;
            float rot=yaw_sp*dt;
            float east=wing.course_x*(1-.5f*rot*rot)-wing.course_y*rot;
            wing.course_y=wing.course_y*(1-.5f*rot*rot)+wing.course_x*rot;
            wing.course_x=east;
            float y_err=wing.course_y*cy-wing.course_x*sy;
            if (thr_cmd!=0.f) alt.target=CLAMP(alt.target+(num)(65536.f*3.0f*thr_cmd*dt),N(1.5),N(250));
            float vz_lo=from_q16(alt.v);
            float h_err=from_q16(alt.target-alt.z);
            float az_lo=bound(2.8f*h_err+3.3f*(3.0f*thr_cmd-vz_lo),-3.5f,3.5f);
            float wing_share_lo=bound((speed-7.f)/10.f,0.f,1.f);
            float pitch_sp_lo=pitch_trim+.30f*stick_fwd;
            if (thr_cmd>0.f) guidance.ax=bound(guidance.ax+3.5f*thr_cmd,-3.f,7.5f);
            guidance.pm=.15f*(31.f*(pitch_sp_lo-pitch)-8.f*gy);
            guidance.rm=.22f*(29.f*(bank_sp-roll)-8.f*gx);
            guidance.ym=.30f*(9.f*y_err+5.f*(yaw_sp-gz));
            guidance.az=az_lo;
            guidance.share=wing_share_lo;
            guidance.pitch=pitch; guidance.pitch_sp=pitch_sp_lo; guidance.gy=gy;
            wing.phase=2;
            return;
        }
    }
    int pilot=wing.supported && wing.request;
    float bank=0, lever=0;
    if (pilot) {
        float right=from_q16(position_stick(stick[0]));
        lever=from_q16(position_stick(stick[1]));  /* positive FLU pitch is nose down */
        guidance.bank_command+=bound(.35f*right-guidance.bank_command,-.48f*dt,.48f*dt);
        bank=guidance.bank_command;
        guidance.pitch_command+=bound(lever-guidance.pitch_command,-.95f*dt,.95f*dt);
    } else {
        if (wing.supported || wing.pilot_active) {
            alt.target=alt.z; alt.rate=0;
        }
        wing.pilot_active=0;
        guidance.bank_command=guidance.pitch_command=0;
    }
    float yaw_rate=-.448f*bank;  /* level coordinated turn at 22 m/s */
    float lateral=from_q16(nav.vel[0])*wing.course_y-from_q16(nav.vel[1])*wing.course_x;
    if (wing.acro && !wing.request) {
        /* Keep steering, yaw, and climb/descent live during return-to-hover deceleration. */
        float r_in=from_q16(position_stick(stick[0]));
        float y_in=from_q16(position_stick(stick[3]));
        float t_in=from_q16(position_stick(stick[6]));
        if (r_in!=0.f) bank=.45f*r_in;
        else if (fresh && wing.speed_ref<3) bank=bound(-.16f*lateral,-.12f,.12f);
        yaw_rate=1.2f*y_in-.448f*bank;
        if (t_in!=0.f) alt.target=CLAMP(alt.target+(num)(65536.f*3.0f*t_in*dt),N(1.5),N(250));
    } else if (!wing.request && fresh && wing.speed_ref<3)
        bank=bound(-.16f*lateral,-.12f,.12f);
    float rotation=yaw_rate*dt;
    float east=wing.course_x*(1-.5f*rotation*rotation)-wing.course_y*rotation;
    wing.course_y=wing.course_y*(1-.5f*rotation*rotation)+wing.course_x*rotation;
    wing.course_x=east;
    float yaw_error=wing.course_y*cy-wing.course_x*sy;
    int hovering=!wing.request && wing.speed_ref<.03f && __builtin_fabsf(u)<.22f &&
                 (!fresh || __builtin_fabsf(lateral)<.24f) && bz_z>.90f &&
                 __builtin_fabsf(pitch)<.055f && __builtin_fabsf(roll)<.055f &&
                 __builtin_fabsf(gx)<.10f && __builtin_fabsf(gy)<.10f;
    if (hovering) {
        if (!wing.settled_since) wing.settled_since=stamp;
        if (stamp-wing.settled_since>=350000) {
            wing.active=wing.valid=wing.acro=0; vtol_active_flag=0; controller.p.mah_kp=N(.06);
            heading_w=controller.q[0]; heading_z=controller.q[3];
            forget_horizontal();
            if (fresh) {
                /* Carry the steady rotor force into the new hover wind trim.
                 * Front-pod x thrust disappears when the hinges go vertical. */
                float tilt=(wing.out.servo[0]-1000+2000-wing.out.servo[1])*.000785398f;
                float forward=9.80665f*pitch+7.0f*tilt;
                float right=9.80665f*roll;
                nav.integral[0]=(num)(65536.f*bound(cy*forward+sy*right,-.40f,.40f));
                nav.integral[1]=(num)(65536.f*bound(sy*forward-cy*right,-.40f,.40f));
            }
            nav.roll_half=(num)(32768.f*roll);
            nav.pitch_half=(num)(32768.f*pitch);
            /* The hover rate PID last ran before conversion. Restart its
             * derivative at the real filtered gyro, not that old sample. */
            for (unsigned i=0;i<3;++i) {
                controller.hov[i].prev=controller.lpf[i].y1;
                controller.hov[i].d_f=0;
            }
            alt.trim=N(.980665);
            return;
        }
    } else wing.settled_since=0;
    float vz=from_q16(alt.v);
    float height_error=from_q16(alt.target-alt.z);
    float az=bound(2.8f*height_error+3.3f*(from_q16(alt.rate)-vz),-3.f,3.f);
    float wing_share=bound((speed-9.f)/11.f,0,1);
    float braking=bound(-ax,0,3);
    /* Groundspeed alone leaves a persistent incidence trim error in wind.
     * Adapt from the independent barometric height loop while wings carry load. */
    /* Independent wing support precedes the end of the conversion transient.
     * Any elevator demand takes control immediately. With a centered stick,
     * finish settling the conversion height or hand over after eight seconds. */
    int manual_pitch=pilot && (wing.pilot_active || lever!=0 ||
                     !position_centered(stick[6]) || stamp-wing.support_since>=8000000 ||
                     (__builtin_fabsf(height_error)<.055f && __builtin_fabsf(vz)<.10f && u>21.7f));
    if (!manual_pitch && wing_share>.35f && stamp-alt.sample_time<=80000)
        wing.incidence_trim=bound(wing.incidence_trim-.025f*height_error*dt,-.12f,.12f);
    /* Incidence affects lift before surfaces acquire full moment authority.
     * Avoid suppressing the vertical loop twice during their overlap. */
    float incidence_share=bound((speed-6.f)/9.f,0,1);
    float pitch_sp=pitch_trim-(1-wing_share)*.102f*braking
                  +incidence_share*bound(wing.incidence_trim-(wing.request?.14f:.09f)*height_error
                                     +.11f*(vz-from_q16(alt.rate)),-.22f,.22f);
    if (manual_pitch) {
        /* Match the conversion elevator at takeover. In wing-borne flight
         * re-trim from vertical speed with the stick centered. Absolute
         * pressure altitude supplies only the return/floor safeguards. */
        if (!wing.pilot_active) {
            wing.incidence_trim=bound(pitch_sp-pitch_trim-.11f*vz,-.14f,.14f);
            wing.pilot_active=1;
        } else if (stamp-alt.sample_time<=80000) {
            /* At a steady ground speed the speed controller's thrust bias
             * estimates the change in drag in the qualified wind range.
             * Leak vertical-rate trim toward that equilibrium: an isolated
             * barometer displacement must not become a persistent target. */
            float drag_trim=wing.speed_i*(.16f-.05f*wing.speed_i);
            float rate_trim=0;
            if (lever==0 && guidance.pitch_command==0 && __builtin_fabsf(vz)<.45f &&
                __builtin_fabsf(vz)>.004f) rate_trim=.25f*vz;
            wing.incidence_trim=bound(wing.incidence_trim+dt*(rate_trim+
                                      .30f*(drag_trim-wing.incidence_trim)),-.14f,.14f);
        }
        pitch_sp=pitch_trim+wing.incidence_trim+.11f*vz+.34f*guidance.pitch_command;
        az=0;
    }
    /* Banking rotates lift away from vertical. Add aerodynamic incidence
     * in proportion to the coordinated-turn load increment (~bank²/2). */
    if (pilot) pitch_sp-=(.34f-.32f*wing.speed_i)*bank*bank;
    float terminal=!wing.request ? bound((3.f-speed)/2.f,0,1) : 0;
    float pm=.15f*((31.f-12.f*terminal)*(pitch_sp-pitch)-(8.f-2.5f*terminal)*gy);
    float rm=.22f*((29.f-10.f*terminal)*(bank-roll)-(8.f-2.f*terminal)*gx);
    float ym=.30f*(9.f*yaw_error+5.f*(yaw_rate-gz));
    if (!wing.acro) {
        /* Only release the lifting motor after multiple fresh fixes show enough
         * forward speed even with a 2 m/s tailwind, stable pressure and attitude. */
        int credible=position_healthy(stamp) && stamp-nav.time<180000 && stamp-alt.sample_time<=80000 &&
               u-2.f>=18.5f && alt.z>=N(3) && alt.target-alt.z<N(.90) && vz>-.45f &&
               __builtin_fabsf(roll)<.32f && __builtin_fabsf(pitch)<.22f;
        if (!wing.request) wing.supported=wing.support_since=0;
        else if (!wing.supported) {
            if (!credible) wing.support_since=0;
            else if (!wing.support_since) wing.support_since=stamp;
            else if (stamp-wing.support_since>=300000) wing.supported=1;
        } else if (u<18.f || vz< -1.1f-2.65f*bound(guidance.pitch_command,0,1) ||
                   __builtin_fabsf(roll)>.55f || alt.z+alt.v<N(1.5) || alt.z+alt.v>N(19)) {
            alt.target=alt.z; alt.rate=0;
            wing.request=wing.supported=wing.support_since=0;
        }
    }
    guidance.pitch=pitch; guidance.pitch_sp=pitch_sp; guidance.gy=gy;
    guidance.share=wing_share; guidance.rm=rm; guidance.ym=ym;
    guidance.az=az; guidance.pm=pm; wing.phase=2;
}

static void vtol_allocate(void) {
    if (guidance.acro_fw) {
        float left_x=bound(guidance.front_x-58.82f*guidance.ym,0,960);
        float right_x=bound(guidance.front_x+58.82f*guidance.ym,0,960);
        wing.out.motor[0]=motor_count(left_x);
        wing.out.motor[1]=motor_count(right_x);
        wing.out.motor[2]=motor_count(0);
        uint16_t tv=(uint16_t)(bound(guidance.tv_us,0.f,450.f)+.5f);
        wing.out.servo[0]=2000-tv;
        wing.out.servo[1]=1000+tv;
        wing.out.servo[2]=(uint16_t)(1500.5f+bound(guidance.flap_us+guidance.roll_us,-450,450));
        wing.out.servo[3]=(uint16_t)(1500.5f+bound(guidance.flap_us-guidance.roll_us,-450,450));
        wing.out.servo[4]=(uint16_t)(1500.5f+bound(guidance.pitch_us,-450,450));
        wing.out.servo[5]=(uint16_t)(1500.5f+bound(guidance.yaw_us,-300,300));
        wing.valid=1; wing.phase=0;
        return;
    }
    float pitch=guidance.pitch,pitch_sp=guidance.pitch_sp,gy=guidance.gy;
    float wing_share=guidance.share,rm=guidance.rm,ym=guidance.ym;
    float speed=guidance.speed,az=guidance.az,pm=guidance.pm;
    float wx=guidance.wx,wz=guidance.wz,rear=guidance.rear,ax=guidance.ax;
    float pitch_trim=guidance.pitch_trim,flap=guidance.flap,tail=guidance.tail;
    /* Altitude and longitudinal force corrections share the lifting rotors
     * until the wings can support the entire bench model. In fixed wing,
     * altitude correction is incidence control and the rear motor is idle. */
    float rotor_az=(1-wing_share)*az;
    float fx=2.5f*(ax-9.80665f*(pitch-pitch_trim));
    float fz=2.5f*rotor_az;
    float rotor_pm=(1-wing_share)*pm;
    float d_rear=(rotor_pm-.05f*fx+.12f*fz)/.42f;
    float front_x=bound(wx+20.f*fx,0,960);
    float tail_motor=bound(rear+40.f*d_rear,0,800)*(1-bound((speed-18.f)/2.f,0,1));
    if (wing.supported) tail_motor=0;
    else if (tail_motor<5) tail_motor=5;
    float front_z=bound(wz+20.f*(fz-(tail_motor-rear)/40.f),0,950);
    if (wing.supported) front_z=0;
    float left_z=bound(front_z+(1-wing_share)*58.82f*rm,0,960);
    float right_z=bound(front_z-(1-wing_share)*58.82f*rm,0,960);
    /* The opposed front-pod x forces supply yaw moment even in fixed wing. */
    float left_x=bound(front_x-58.82f*ym,0,960),right_x=bound(front_x+58.82f*ym,0,960);
    float l=__builtin_sqrtf(left_x*left_x+left_z*left_z);
    float r=__builtin_sqrtf(right_x*right_x+right_z*right_z);
    wing.out.motor[0]=motor_count(l); wing.out.motor[1]=motor_count(r);
    wing.out.motor[2]=motor_count(tail_motor);
    /* Keep the cruise geometry even if an overspeed command cuts both front
     * motors and leaves their commanded thrust-vector angle indeterminate. */
    wing.out.servo[0]=wing.supported ? 2000 : (uint16_t)(1000.5f+hinge(left_x,left_z));
    wing.out.servo[1]=wing.supported ? 1000 : (uint16_t)(2000.5f-hinge(right_x,right_z));
    float roll_us=guidance.acro_early ? guidance.roll_us
                  : bound(wing_share*rm*1031.f/(.111f*speed*speed+.5f),-250,250);
    /* At the 24 m/s end of the simulated wind envelope the tail moment
     * approaches 11 Nm/rad. Limit rate feedback to about 9.5/s for the
     * 0.15 kg m² pitch inertia and the delayed actuator/IMU path. */
    float v_scale=(wing.acro && guidance.u_body>22.f) ? (484.f/(guidance.u_body*guidance.u_body)) : 1.f;
    float pitch_us=guidance.acro_early ? guidance.pitch_us
                   : bound(wing_share*v_scale*1031.f*(.78f*(pitch_sp-pitch)-.13f*gy
                         -.05f*fx/(.0186f*speed*speed+.25f)),-250,250);
    float yaw_us=guidance.acro_early ? guidance.yaw_us : 0.f;
    float common_flap=guidance.acro_early ? guidance.flap_us : flap;
    float common_tail=guidance.acro_early ? 0.f : tail;
    wing.out.servo[2]=(uint16_t)(1500.5f+bound(common_flap+roll_us,-450,450));
    wing.out.servo[3]=(uint16_t)(1500.5f+bound(common_flap-roll_us,-450,450));
    wing.out.servo[4]=(uint16_t)(1500.5f+bound(common_tail+pitch_us,-450,450));
    wing.out.servo[5]=(uint16_t)(1500.5f+bound(yaw_us,-300,300)); wing.valid=1; wing.phase=0;
}

static void vtol_control(uint32_t stamp) {
    if (wing.phase==1) vtol_attitude(stamp);
    else if (wing.phase==2) vtol_allocate();
    else vtol_speed(stamp);
}
