/* Real-time bench profile. Included only in the timer/CRSF application. */
#include "dma_ring.h"
#include "uart_regs.h"
#include <stddef.h>

#define UART1(off) REG(DH_SOC_UART1_BASE, off)
enum { RC_LOW=172, RC_MID=992, RC_HIGH=1811, TICK_US=2000, RC_LOST_US=100000,
       IMU_LOST_US=6000, WRAP8=1u<<8, HALF10=1u<<10, TICKS=WRAP8|HALF10 };

static const uint8_t crc_table[256]={
#include "crsf_crc.inc"
};
#ifndef GAZEBO_NATIVE_RT
static dh_dma_ring radio;
static volatile uint8_t radio_bytes[256] __attribute__((aligned(4)));
#endif
static uint8_t packet[62], phase, length, used, checksum;
#if defined(GAZEBO_POSITION)
static uint16_t stick[16];
#elif defined(GAZEBO_ALTITUDE)
static uint16_t stick[11];
#else
static uint16_t stick[5];
#endif
#ifdef GAZEBO_NATIVE_RT
static uint32_t rc_stamp, imu_stamp;
#else
static uint32_t rc_stamp, imu_stamp, drain_stamp;
#endif
static unsigned rc_valid, low_seen, arm_edge, armed, cut;
static qf heading_w, heading_z;
static volatile uint32_t released, running_job, expected_event, timer_fault;
volatile uint32_t rt_releases, rt_updates, rt_misses, rt_bad_crc, rt_peak_rx;
#ifdef GAZEBO_VTOL
static unsigned vtol_active_flag;
#endif
#ifdef GAZEBO_POSITION
#include "position.h"
#endif
#ifdef GAZEBO_ALTITUDE
#include "altitude.h"
#endif
#ifdef GAZEBO_VTOL
#include "unalaska.h"
#endif

static void receiver_packet(void) {
#if defined(GAZEBO_NATIVE_RT) && defined(GAZEBO_VTOL)
    if (getenv("DH_CRSF_TRACE")) {
        fprintf(stderr,"RC %u %u ",now(),rt_bad_crc);
        for (unsigned i=0;i+1u<length;++i) fprintf(stderr,"%02x",packet[i]);
        fputc('\n',stderr);
    }
#endif
    if (packet[0]==0x14 && length>=12 && !packet[3]) { cut=1; low_seen=arm_edge=0; return; }
    if (packet[0]!=0x16 || length<24) return;
#ifdef GAZEBO_POSITION
    /* Packed bit positions are fixed. Constant shifts avoid recomputing them for
     * each channel during back-to-back 420 kbaud receiver frames. */
    #pragma GCC unroll 16
#endif
    for (unsigned ch=0; ch<sizeof(stick)/sizeof(stick[0]); ++ch) {
        unsigned bit=11*ch, off=1+bit/8;
        unsigned v=packet[off]|((unsigned)packet[off+1]<<8)|((unsigned)packet[off+2]<<16);
        stick[ch]=(v>>(bit%8))&2047;
    }
    rc_stamp=now(); rc_valid=1;
#ifdef GAZEBO_ALTITUDE
    altitude_receiver(rc_stamp);
#endif
#ifdef GAZEBO_POSITION
    position_receiver(rc_stamp);
#ifdef GAZEBO_VTOL
    vtol_receiver(rc_stamp);
    if (stick[4]<600 && stick[2]<=240 && stick[5]>=250 && stick[5]<=350) {
        /* Explicit host sim-reset while disarmed: zero attitude, heading, nav, and pad altitude. */
        controller.q[0]=heading_w=Q(1);
        controller.q[1]=controller.q[2]=controller.q[3]=heading_z=0;
        for (unsigned i=0;i<3;++i) controller.mah_i[i]=0;
        nav.samples=0;
        position_disarm();
        alt.needs_pad=1; alt.pad_samples=0; alt.observation=0;
        vtol_disarm();
        cut=1; arm_edge=low_seen=0; return;
    }
    if ((!armed && stick[2]>240) || stick[5]<=1400) { cut=1; arm_edge=low_seen=0; return; }
#else
    if (stick[2]>240 || stick[5]<=1400) { cut=1; arm_edge=low_seen=0; return; }
#endif
    if (!position_centered(stick[6]) && !armed) { arm_edge=low_seen=0; return; }
#endif
    if (stick[4]<600) {
        if (armed) cut=1;
        low_seen=stick[2]<=240; arm_edge=0;
    } else if (stick[4]>1400 && low_seen && stick[2]<=240) {
        arm_edge=1; low_seen=0;
    } else if (stick[2]>240) {
        low_seen=arm_edge=0;
    }
}

static void receiver_byte(uint8_t b) {
    if (phase==0) { phase=b==0xc8; return; }
    if (phase==1) {
        if (b<2 || b>62) { phase=b==0xc8; return; }
        length=b; used=checksum=0; phase=2; return;
    }
    if (used+1u<length) {
        packet[used++]=b; checksum=crc_table[checksum^b]; return;
    }
    if (checksum==b) receiver_packet(); else ++rt_bad_crc;
    phase=0;
}

#if defined(GAZEBO_VTOL) && !defined(GAZEBO_CRSF_BYTEWISE_TEST)
static void receiver_span(const volatile uint8_t *bytes,unsigned size) {
    while (size) {
        /* Complete, contiguous RC frames are common at 420 kbaud. Validate
         * every byte before applying the frame. The byte parser carries prefix
         * and partial-frame state across DMA ring wraps and timer releases. */
        if (size>=26 && !phase && bytes[0]==0xc8 && bytes[1]==24 && bytes[2]==0x16) {
            uint8_t rem=0;
            #pragma GCC unroll 23
            for (unsigned i=0;i<23;++i) {
                uint8_t b=bytes[i+2];
                packet[i]=b;
                rem=crc_table[rem^b];
            }
            length=24;
            if (rem==bytes[25]) receiver_packet(); else ++rt_bad_crc;
            bytes+=26; size-=26;
        } else {
            receiver_byte(*bytes++);
            --size;
        }
    }
}
#endif

static void receive_radio(void) {
#ifdef GAZEBO_NATIVE_RT
#if defined(GAZEBO_VTOL) && !defined(GAZEBO_CRSF_BYTEWISE_TEST)
    static unsigned ring_offset;
    unsigned first=256-ring_offset;
    if (first>native_rx_count) first=native_rx_count;
    receiver_span(native_rx,first);
    receiver_span(native_rx+first,native_rx_count-first);
    ring_offset=(ring_offset+native_rx_count)&255;
#else
    for (unsigned n=0;n<native_rx_count;++n) receiver_byte(native_rx[n]);
#endif
#else
    uint32_t available, stamp=now();
    uint32_t errors=UART1(DH_UART_EVENTS_OFFSET)&(DH_UART_EVENTS_FRAMING_ERROR_MASK |
                                                  DH_UART_EVENTS_RX_OVERFLOW_MASK);
    if (!dh_dma_ring_available(&radio,&available)) hil_stop();
    if (stamp-drain_stamp>5500 || errors || available>96) {
        /* At full 420 kbaud the 256-byte ring laps in 6.095 ms. */
        cut=1; rc_valid=arm_edge=low_seen=phase=0;
        if (errors) UART1(DH_UART_EVENTS_OFFSET)=errors;
        if (!dh_dma_ring_advance(&radio,available)) hil_stop();
    } else {
        if (available>rt_peak_rx) rt_peak_rx=available;
#ifdef GAZEBO_VTOL
        unsigned first=256-(radio.read&255);
        if (first>available) first=available;
        receiver_span(radio_bytes+(radio.read&255),first);
        receiver_span(radio_bytes,available-first);
#else
        for (unsigned n=0;n<available;++n) receiver_byte(radio_bytes[(radio.read+n)&255]);
#endif
        if (available && !dh_dma_ring_advance(&radio,available)) hil_stop();
    }
    drain_stamp=stamp;
#endif
}

#ifndef GAZEBO_NATIVE_RT
__attribute__((interrupt("machine"), aligned(4))) void rt_timer_irq(void) {
    uint32_t events=TIMER(DH_TIMERS_EVENTS_OFFSET)&TICKS;
    TIMER(DH_TIMERS_EVENTS_OFFSET)=events;
    if (events!=expected_event || running_job || released) {
        ++rt_misses; timer_fault=1;
        TIMER(DH_TIMERS_TIMER_RUN_OFFSET)=0;
        TIMER(DH_TIMERS_IRQ_ENABLE_OFFSET)=0;
    } else {
        expected_event=events^TICKS; ++rt_releases; released=1;
    }
}
#endif

static void disarm(void) {
#ifdef GAZEBO_VTOL
    vtol_disarm();
#endif
#ifdef GAZEBO_POSITION
    position_disarm();
#endif
#ifdef GAZEBO_ALTITUDE
    altitude_disarmed();
#endif
#ifndef GAZEBO_NATIVE_RT
    __asm__ volatile("csrci mstatus,8" ::: "memory");
#endif
    TIMER(DH_TIMERS_TIMER_RUN_OFFSET)=0;
    TIMER(DH_TIMERS_IRQ_ENABLE_OFFSET)=0;
    TIMER(DH_TIMERS_EVENTS_OFFSET)=TICKS;
    armed=rc_valid=arm_edge=low_seen=cut=0;
    released=running_job=timer_fault=0;
}

static void pilot_command(void) {
#ifdef GAZEBO_POSITION
    uint32_t stamp=now();
    /* Keep the slower horizontal work on a release between vertical updates. */
    if (!alt.scheduled || (int32_t)(stamp-alt.next_control)<0) {
#ifdef GAZEBO_VTOL
        if (wing.active) vtol_control(stamp);
        else
#endif
        position_control(stamp);
    }
#ifdef GAZEBO_VTOL
    if (wing.active && wing.valid) { nav.yaw_rate=0; input.thrust=0; return; }
#endif
    qf qx=NTOQ(nav.roll_half), qy=NTOQ(nav.pitch_half);
    num z=nav.flying && !position_centered(stick[3]) ?
          MUL(CLAMP(((int)stick[3]-RC_MID)*80,-N(1),N(1)),N(.8)) : 0;
#ifdef GAZEBO_VTOL
    /* Advance the hold heading through the stopping turn. A discontinuous
     * rate request leaves the reference behind the moving front hinges. */
    num yaw_error=z-nav.yaw_rate;
    /* A 0.256 s taper smooths the end of the 1.6 rad/s² slew. Round away
     * from zero so the reference reaches exactly zero on release. */
    num yaw_delta=(yaw_error+(yaw_error<0 ? -127 : 127))/128;
    yaw_delta=CLAMP(yaw_delta,-N(1.6*.002),N(1.6*.002));
    nav.yaw_rate+=yaw_delta;
    z=nav.yaw_rate;
#endif
#else
    num x=CLAMP(((int)stick[0]-RC_MID)*80,-65536,65536);
    num y=CLAMP(((int)stick[1]-RC_MID)*80,-65536,65536);
    num z=CLAMP(((int)stick[3]-RC_MID)*80,-65536,65536);
    /* About 17 degrees roll/pitch at full stick. Integrate the yaw setpoint
     * at one radian/s at full stick, retaining heading on release. */
    qf qx=NTOQ(MUL(x,N(0.15))), qy=NTOQ(MUL(y,N(0.15)));
#endif
    qf qw=Q(1)-HALFQ(QMUL(qx,qx)+QMUL(qy,qy));
    qf step=MULNQ(z,controller.p.half_dt);
    qf nw=heading_w-QMUL(heading_z,step), nz=heading_z+QMUL(heading_w,step);
    qf norm=Q(1.5)-HALFQ(QMUL(nw,nw)+QMUL(nz,nz));
    heading_w=QMUL(nw,norm); heading_z=QMUL(nz,norm);
    input.att_cmd[0]=QMUL(heading_w,qw);
    input.att_cmd[1]=QMUL(heading_w,qx)-QMUL(heading_z,qy);
    input.att_cmd[2]=QMUL(heading_w,qy)+QMUL(heading_z,qx);
    input.att_cmd[3]=QMUL(heading_z,qw);
    input.rate_ff[2]=z;
#ifdef GAZEBO_VTOL
    /* Feed the known command ramp forward by 80 ms in the rate loop.
     * The accumulated heading is still the integral of the reference. */
    input.rate_ff[2]+=40*yaw_delta;
#endif
#ifdef GAZEBO_POSITION
    input.thrust=0;
#else
    int throttle=CLAMP((int)stick[2]-RC_LOW,0,RC_HIGH-RC_LOW);
    input.thrust=(throttle*N(0.980665))/820;
#endif
}

static int acquire(void) {
    read_registers(BMI_STATUS,3);
    if ((received[2]&FRESH_AG)!=FRESH_AG) return 0;
    read_registers(BMI_DATA,BURST_BYTES);
    for (unsigned i=0;i<3;++i) {
        input.accel[i]=axis(2+2*i); input.gyro[i]=axis(8+2*i);
    }
    imu_stamp=now();
    return 1;
}

static void update_actuators(void) {
    outputs_t out;
    pilot_command();
#ifdef GAZEBO_ALTITUDE
    altitude_control(now());
    if (cut) { disarm(); return; }
#endif
#ifdef GAZEBO_VTOL
    if (wing.active && wing.valid) {
        vtol_observe(&input,&controller);
        publish(&wing.out);
        ++rt_updates;
        return;
    }
#endif
#ifdef GAZEBO_VTOL
    unalaska_hover_step(&input,&controller,&out);
#else
    control_step(&input,&controller,&out);
#endif
#ifdef GAZEBO_ALTITUDE
    alt.saturated=0;
#ifdef GAZEBO_VTOL
    for (unsigned i=0;i<2;++i)
        if (out.motor[i]<=50 || out.motor[i]>=2044) alt.saturated=1;
    if (out.motor[2]<=1050 || out.motor[2]>=2044) alt.saturated=1;
#else
    for (unsigned i=0;i<3;++i)
        if (out.motor[i]<=50 || out.motor[i]>=2044) alt.saturated=1;
#endif
#ifdef GAZEBO_POSITION
    nav.limited=alt.saturated;
#endif
    if (!altitude_active() && stick[2]<=240) {
        out.motor[0]=48; out.motor[1]=48;
#ifdef GAZEBO_VTOL
        out.motor[2]=1048; /* bidirectional rear ESC neutral (1500 us = stopped) */
#else
        out.motor[2]=48;
#endif
    }
#else
    if (stick[2]<=240) for (unsigned i=0;i<3;++i) out.motor[i]=48;
#endif
    publish(&out);
    ++rt_updates;
}

static void arm(void) {
    /* Disarmed fixture starts level. A new arm clears old PID and heading history. */
#ifdef GAZEBO_POSITION
    qf prior_attitude[4];
    for (unsigned i=0;i<4;++i) prior_attitude[i]=controller.q[i];
#endif
    uint8_t *state=(uint8_t *)&controller;
    for (size_t i=offsetof(state_t,notch);i<sizeof(controller);++i) state[i]=0;
#ifdef GAZEBO_POSITION
    for (unsigned i=0;i<4;++i) controller.q[i]=prior_attitude[i];
    /* At a quiet upright pad, q.w/q.z carry its yaw. Keep the accumulated
     * heading through a deliberate disarm and a later arm on the same pad. */
    qf nw=prior_attitude[0],nz=prior_attitude[3];
    qf norm=Q(1.5)-HALFQ(QMUL(nw,nw)+QMUL(nz,nz));
    heading_w=QMUL(nw,norm); heading_z=QMUL(nz,norm);
#else
    controller.q[0]=heading_w=Q(1); heading_z=0;
#endif
    update_actuators();
    TIMER(DH_TIMERS_COMPARE10_OFFSET)=2000;
    TIMER(DH_TIMERS_APPLY_OFFSET)=HALF10;
    TIMER(DH_TIMERS_EVENTS_OFFSET)=TICKS;
    TIMER(DH_TIMERS_IRQ_ENABLE_OFFSET)=TICKS;
    expected_event=HALF10; released=running_job=timer_fault=0;
    armed=1; arm_edge=low_seen=0;
    TIMER(DH_TIMERS_TIMER_RUN_OFFSET)=7;
#ifndef GAZEBO_NATIVE_RT
    __asm__ volatile("csrw mie,%0\ncsrsi mstatus,8" :: "r"(1u<<(16+DH_SOC_TIMER2_FAST_IRQ)) : "memory");
#endif
}

static void rt_run(void) {
    controller.p.half_dt=Q(0.001);
    controller.p.mah_ki_dt=N(0.3*0.002);
#ifdef GAZEBO_POSITION
    /* Simulator gyros have no synthetic bias. Slow gravity correction avoids
     * interpreting horizontal acceleration commands as a stationary gravity vector. */
    controller.p.mah_kp=N(.06); controller.p.mah_ki_dt=0;
#endif
    controller.p.accel_alpha=N(1-(1-.1115)*(1-.1115));
    for (unsigned i=0;i<3;++i) {
        pid_params_t *p=&controller.p.hov[i];
        p->ki_dt=N(.25*.002); p->kd_dt=i==2 ? 0 : N(.002/.002); p->d_alpha=N(.36);
        p=&controller.p.fw[i]; p->ki_dt=N(.15*.002); p->kd_dt=N(.001/.002); p->d_alpha=N(.36);
    }
#ifdef GAZEBO_POSITION
    /* In the bench plant, normalized hover-mixer torque gives approximately
     * 19.3 rad/s^2 on roll and 35 rad/s^2 on pitch. Target similar body-rate
     * damping on those axes before closing the delayed GNSS velocity loop. */
    controller.p.hov[0].kp=N(.55);
    controller.p.hov[1].kp=N(.32);
    for (unsigned i=0;i<2;++i) {
        controller.p.hov[i].ki_dt=N(.12*.002);
        /* Lead the filtered gyro by 30 ms to damp the measured delayed
         * pitch and roll response without predicting a fresh IMU sample. */
        controller.p.hov[i].kd_dt=MUL(controller.p.hov[i].kp,N(.030/.002));
        controller.p.hov[i].d_alpha=N(.12);
        controller.p.hov[i].kff=0;
        controller.p.att_kp_h[i]=N(8);
    }
#endif
    /* At model hover one active front hinge gives about 2.19 rad/s² per
     * normalized yaw command. Target ~7.7/s yaw-rate feedback at small tilt. */
    controller.p.hov[2].kp=N(3.5);
#ifndef GAZEBO_NATIVE_RT
    TIMER(DH_TIMERS_CHANNEL_MODE10_OFFSET)=2; /* compare IRQ, output disabled */
    UART1(DH_UART_CONFIGURATION_OFFSET)=DH_UART_CONFIGURATION_RX_ENABLE_MASK;
    UART1(DH_UART_BAUD_OFFSET)=3441; /* existing 420 kbaud 8 MHz profile */
    UART1(DH_UART_COMMAND_OFFSET)=DH_UART_COMMAND_APPLY_MASK;
    if (!dh_dma_ring_start(&radio,0,1,(uintptr_t)radio_bytes,sizeof(radio_bytes))) hil_stop();
    drain_stamp=now();
#endif
    for (;;) {
#ifdef GAZEBO_NATIVE_RT
        native_next();
        if (armed) released=1;
#endif
        if (armed && !released && !timer_fault) continue;
        if (armed) {
#ifndef GAZEBO_NATIVE_RT
            __asm__ volatile("csrci mstatus,8" ::: "memory");
#endif
            running_job=1; released=0;
#ifndef GAZEBO_NATIVE_RT
            __asm__ volatile("csrsi mstatus,8" ::: "memory");
#endif
        }
        receive_radio();
#ifdef GAZEBO_ALTITUDE
        if (altitude_supervise(now())) cut=1;
#endif
        if (timer_fault || cut || (rc_valid && now()-rc_stamp>=RC_LOST_US)) {
            disarm(); continue;
        }
        int fresh=acquire();
        if (armed) {
            if (now()-imu_stamp>=IMU_LOST_US) disarm();
            else if (fresh) update_actuators();
        } else if (fresh && arm_edge && rc_valid && stick[4]>1400 && stick[2]<=240) {
            arm();
#ifdef GAZEBO_POSITION
        } else if (fresh) {
            /* Observe passive rotation while disarmed. Timer outputs stay disabled;
             * arm() resets all old PID/filter history and retains the attitude only. */
            outputs_t unused;
            control_step(&input,&controller,&unused);
#endif
        }
        running_job=0;
    }
}
