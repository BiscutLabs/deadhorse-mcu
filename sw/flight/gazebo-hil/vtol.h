/* Optional external Gazebo bench profile. GNSS ground track is the only speed observation. */
void vtol_observe(const inputs_t *in,state_t *s);
static struct {
    unsigned active, request, high, valid, supported, phase;
    uint32_t last, support_since, settled_since;
    float speed_ref, speed_i, course_x, course_y, last_speed, incidence_trim;
    outputs_t out;
} wing;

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
static float from_q16(num x) { return x*(1.f/65536.f); }
static void vtol_disarm(void) {
    wing.active=wing.request=wing.valid=wing.high=0;
    wing.supported=wing.support_since=0;
    wing.settled_since=wing.phase=0;
    controller.p.mah_kp=N(.06);
}

static void vtol_receiver(uint32_t stamp) {
    if (stick[2]<600) { wing.request=wing.high=0; return; }
    if (stick[2]<=1400 || wing.high) return;
    wing.high=1;
    if (!armed || !nav.flying || !position_healthy(stamp) || alt.z<N(3) ||
        stamp-alt.sample_time>80000 || alt_mode!=ALT_HOLD) return;
    if (wing.active) return;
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
    wing.supported=wing.support_since=0;
    wing.settled_since=wing.phase=0;
    /* During sustained longitudinal acceleration the IMU observes specific force.
     * The simulator's bias-free gyro can propagate the established attitude. */
    controller.p.mah_kp=0;
    wing.speed_ref=wing.speed_i=0; wing.last=stamp-20000;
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
    float dt,u,ax,speed,wx,wz,rear,pitch_trim,flap,tail;
    float pitch,pitch_sp,gy,share,rm,ym,az,pm;
} guidance;

static void vtol_speed(uint32_t stamp) {
    if (stamp-wing.last<20000) return;
    float dt=bound((stamp-wing.last)*1.e-6f,.016f,.032f);
    wing.last=stamp;
    int fresh=position_healthy(stamp);
    float u=from_q16(nav.vel[0])*wing.course_x+from_q16(nav.vel[1])*wing.course_y;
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
    guidance.dt=dt; guidance.u=u; guidance.ax=ax; guidance.speed=speed;
    guidance.wx=wx; guidance.wz=wz; guidance.rear=rear;
    guidance.pitch_trim=pitch_trim; guidance.flap=flap; guidance.tail=tail;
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
    float bank=wing.supported && wing.request ? .15f*from_q16(position_stick(stick[0])) : 0;
    float yaw_rate=-.448f*bank;  /* level coordinated turn at 22 m/s */
    float lateral=from_q16(nav.vel[0])*wing.course_y-from_q16(nav.vel[1])*wing.course_x;
    if (!wing.request && fresh && wing.speed_ref<3)
        bank=bound(-.16f*lateral,-.12f,.12f);
    float rotation=yaw_rate*dt;
    float east=wing.course_x*(1-.5f*rotation*rotation)-wing.course_y*rotation;
    wing.course_y=wing.course_y*(1-.5f*rotation*rotation)+wing.course_x*rotation;
    wing.course_x=east;
    float yaw_error=wing.course_y*cy-wing.course_x*sy;
    float gx=.00106423f*input.gyro[0],gy=.00106423f*input.gyro[1],gz=.00106423f*input.gyro[2];
    int hovering=!wing.request && wing.speed_ref<.03f && __builtin_fabsf(u)<.22f &&
                 (!fresh || __builtin_fabsf(lateral)<.24f) &&
                 __builtin_fabsf(pitch)<.055f && __builtin_fabsf(roll)<.055f &&
                 __builtin_fabsf(gx)<.10f && __builtin_fabsf(gy)<.10f;
    if (hovering) {
        if (!wing.settled_since) wing.settled_since=stamp;
        if (stamp-wing.settled_since>=350000) {
            wing.active=wing.valid=0; controller.p.mah_kp=N(.06);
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
    if (wing_share>.35f && stamp-alt.sample_time<=80000)
        wing.incidence_trim=bound(wing.incidence_trim-.025f*height_error*dt,-.12f,.12f);
    /* Incidence affects lift before surfaces acquire full moment authority.
     * Avoid suppressing the vertical loop twice during their overlap. */
    float incidence_share=bound((speed-6.f)/9.f,0,1);
    float pitch_sp=pitch_trim-(1-wing_share)*.102f*braking
                  +incidence_share*bound(wing.incidence_trim-.09f*height_error
                                     +.11f*(vz-from_q16(alt.rate)),-.22f,.22f);
    float terminal=!wing.request ? bound((3.f-speed)/2.f,0,1) : 0;
    float pm=.15f*((31.f-12.f*terminal)*(pitch_sp-pitch)-(8.f-2.5f*terminal)*gy);
    float rm=.22f*(29.f*(bank-roll)-8.f*gx);
    float ym=.30f*(9.f*yaw_error+5.f*(yaw_rate-gz));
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
    } else if (u<18.f || vz< -1.1f || __builtin_fabsf(roll)>.55f || alt.target-alt.z>N(1.5)) {
        wing.request=wing.supported=wing.support_since=0;
    }
    guidance.pitch=pitch; guidance.pitch_sp=pitch_sp; guidance.gy=gy;
    guidance.share=wing_share; guidance.rm=rm; guidance.ym=ym;
    guidance.az=az; guidance.pm=pm; wing.phase=2;
}

static void vtol_allocate(void) {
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
    float roll_us=bound(wing_share*rm*1031.f/(.111f*speed*speed+.5f),-250,250);
    /* At the 24 m/s end of the simulated wind envelope the tail moment
     * approaches 11 Nm/rad. Limit rate feedback to about 9.5/s for the
     * 0.15 kg m² pitch inertia and the delayed actuator/IMU path. */
    float pitch_us=bound(wing_share*1031.f*(.78f*(pitch_sp-pitch)-.13f*gy
                         -.05f*fx/(.0186f*speed*speed+.25f)),-250,250);
    wing.out.servo[2]=(uint16_t)(1500.5f+bound(flap+roll_us,-450,450));
    wing.out.servo[3]=(uint16_t)(1500.5f+bound(flap-roll_us,-450,450));
    wing.out.servo[4]=(uint16_t)(1500.5f+bound(tail+pitch_us,-450,450));
    wing.out.servo[5]=1500; wing.valid=1; wing.phase=0;
}

static void vtol_control(uint32_t stamp) {
    if (wing.phase==1) vtol_attitude(stamp);
    else if (wing.phase==2) vtol_allocate();
    else vtol_speed(stamp);
}
