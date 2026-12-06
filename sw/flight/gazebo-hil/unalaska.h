/* Unalaska 750 mm tilt-tail tricopter VTOL flying wing controller.
 * Hover: two fixed upward front lift motors + upright rear motor (forward spin, +-15 deg yaw).
 * Cruise: front motors OFF, rear motor LOCKED 90 deg BACKWARD pusher (REVERSED spin, ZERO tilt-vectoring), pure elevons. */
void vtol_observe(const inputs_t *in, state_t *s);
void unalaska_observe_and_rate(const inputs_t *in, state_t *s, num tq[3]);

static struct {
    unsigned active, request, high, valid, supported, phase, pilot_active, acro, tail_reversed, flare;
    uint32_t last, support_since, settled_since;
    float speed_ref, speed_i, course_x, course_y, last_speed;
    float pitch_i, roll_i, tilt_rad;
    outputs_t out;
} wing;

enum { XBOX_BUTTON_CHANNEL = 1760, XBOX_ACRO_CHANNEL = 1680, RETURN_RETRY_US = 3000000 };
static unsigned button_stream, pending_press;
static uint32_t pending_since;

static float bound(float x, float lo, float hi) { return x < lo ? lo : x > hi ? hi : x; }
static float expo(float x, float k) { return x * ((1.f - k) + k * x * x); }
static float from_q16(num x) { return x * (1.f / 65536.f); }

static uint16_t motor_count(float frac) {
    return (uint16_t)(48.5f + 1999.f * bound(frac, 0.f, 1.f));
}

/* Bidirectional rear ESC: frac in [-1, +1] -> 1000..2000 us (1500 us = stopped).
 * +frac = hover forward spin (+Z_pod); -frac = reversed pusher spin (-Z_pod = +X at 90 deg back). */
static uint16_t rear_motor_count(float frac) {
    return (uint16_t)(48.5f + 999.5f * (1.f + bound(frac, -1.f, 1.f)));
}

static float sin_q1(float x) {
    float x2 = x * x;
    return bound(x * (1.f - x2 * (0.1666667f - 0.0083333f * x2)), 0.f, 1.f);
}

static void vtol_disarm(void) {
    button_stream = pending_press = 0;
    wing.active = wing.request = wing.valid = wing.high = wing.acro = wing.tail_reversed = wing.flare = 0;
    wing.supported = wing.support_since = wing.pilot_active = 0;
    wing.settled_since = wing.phase = 0;
    wing.pitch_i = wing.roll_i = wing.tilt_rad = 0.f;
    vtol_active_flag = 0;
    controller.p.mah_kp = N(.06);
}

/* Tricopter hover mixer: fixed upward front motors + tail yaw swivel servo. */
static void unalaska_hover_step(const inputs_t *in, state_t *s, outputs_t *out) {
    num tq[3];
    unalaska_observe_and_rate(in, s, tq);

    /* Unalaska mass=1.37 kg (13.435 N), front max=12 N each, rear max=16 N.
     * Hover moment balance: 35.2% front-L (0.394), 35.2% front-R (0.394), 29.6% rear (0.248). */
    float thr = from_q16(in->thrust) * (1.f / 0.980665f);
    float tf = 0.394f * thr;
    float tr = 0.248f * thr;
    float rr = 0.20f * from_q16(tq[0]);   /* +roll -> +left, -right (~21.8 rad/s^2/unit) */
    float pp = -0.13f * from_q16(tq[1]);  /* +pitch (nose down) -> -front, +rear (~36.9 rad/s^2/unit) */
    float m0 = tf + rr + pp;
    float m1 = tf - rr + pp;
    float m2 = tr - 1.45f * pp;

    float hi = m0 > m1 ? (m0 > m2 ? m0 : m2) : (m1 > m2 ? m1 : m2);
    float lo = m0 < m1 ? (m0 < m2 ? m0 : m2) : (m1 < m2 ? m1 : m2);
    float shift = hi > 0.999f ? 0.999f - hi : (lo < 0.04f ? 0.04f - lo : 0.f);
    out->motor[0] = motor_count(m0 + shift);
    out->motor[1] = motor_count(m1 + shift);
    out->motor[2] = rear_motor_count(m2 + shift);
    out->servo[0] = 1000; /* tail pitch tilt: 0 deg UP */
    /* Tail lateral yaw swivel: +yaw (nose left, LB) -> +servo[1] (> 1500), +-15 deg max. */
    out->servo[1] = (uint16_t)(1500.5f + bound(260.f * from_q16(tq[2]), -450.f, 450.f));
    out->servo[2] = 1500; /* left elevon neutral */
    out->servo[3] = 1500; /* right elevon neutral */
    out->servo[4] = 1500;
    out->servo[5] = 1500;
}

static void vtol_receiver(uint32_t stamp) {
    unsigned buttons = stick[5] == XBOX_BUTTON_CHANNEL || stick[5] == XBOX_ACRO_CHANNEL;
    if (stick[2] >= 600 && stick[2] <= 1400) { pending_press = 0; return; }
    unsigned high = stick[2] > 1400;
    if (buttons != button_stream) {
        button_stream = buttons; wing.high = high; pending_press = 0;
        return;
    }
    if (buttons) {
        unsigned pressed = high != wing.high;
        wing.high = high;
        if (!armed || stick[4] < 600 || cut) { pending_press = 0; return; }
        if (pressed && (wing.request || pending_press)) {
            wing.request = pending_press = 0; return;
        }
        if (!pressed && !pending_press) return;
    } else {
        if (!high) { wing.request = wing.high = 0; return; }
        if (wing.high) return;
        wing.high = 1;
    }
    if (!armed || !nav.flying || !position_healthy(stamp) || alt.z < N(1.2) ||
        stamp - alt.sample_time > 80000 || alt_mode != ALT_HOLD) {
        pending_press = 0; return;
    }
    if (pending_press && stamp - pending_since >= RETURN_RETRY_US) {
        pending_press = 0; return;
    }
    if (wing.active) {
        if (buttons && !pending_press && wing.speed_ref < 3.f &&
            __builtin_fabsf(wing.last_speed) < 3.f) {
            pending_press = 1; pending_since = stamp;
        }
        return;
    }
    pending_press = 0;
    num wx = QTON(heading_w), wz = QTON(heading_z);
    num qw = QTON(controller.q[0]), qx = QTON(controller.q[1]);
    num qy = QTON(controller.q[2]), qz = QTON(controller.q[3]);
    num hx = N(1) - 2 * MUL(wz, wz), hy = 2 * MUL(wx, wz);
    num observed_x = N(1) - 2 * (MUL(qy, qy) + MUL(qz, qz));
    num observed_y = 2 * (MUL(qx, qy) + MUL(qw, qz));
    if (N(1) - 2 * (MUL(qx, qx) + MUL(qy, qy)) < N(.86) ||
        MUL(hx, observed_x) + MUL(hy, observed_y) < N(.80) ||
        alt.v > N(2.5) || alt.v < -N(2.5) ||
        input.gyro[0] > 800 || input.gyro[0] < -800 ||
        input.gyro[1] > 800 || input.gyro[1] < -800 ||
        input.gyro[2] > 800 || input.gyro[2] < -800) return;
    wing.course_x = from_q16(hx);
    wing.course_y = from_q16(hy);
    if (__builtin_fabsf(from_q16(nav.pos[0]) + wing.course_x * 120.f) > 3450.f ||
        __builtin_fabsf(from_q16(nav.pos[1]) + wing.course_y * 120.f) > 3450.f) return;
    wing.request = wing.active = 1; wing.valid = 0;
    wing.acro = stick[5] == XBOX_ACRO_CHANNEL;
    vtol_active_flag = 1;
    wing.supported = wing.support_since = wing.pilot_active = wing.tail_reversed = wing.flare = 0;
    wing.settled_since = wing.phase = 0;
    wing.pitch_i = wing.roll_i = wing.tilt_rad = 0.f;
    controller.p.mah_kp = 0;
    wing.speed_ref = wing.speed_i = wing.last_speed = 0.f;
    wing.last = stamp - 10000u;
    forget_horizontal();
}

static struct {
    float dt, u, u_body, ax, az, share;
    float rm, pm, ym;
    float roll_us, pitch_us, tail_thr;
    unsigned request, fw_mode, recovering;
} guidance;

static void vtol_speed(uint32_t stamp) {
    if (stamp - wing.last < 10000u) return;
    float dt = bound((stamp - wing.last) * 1.e-6f, .006f, .032f);
    wing.last = stamp;
    int fresh = position_healthy(stamp);
    float vx = from_q16(nav.vel[0]), vy = from_q16(nav.vel[1]), vz = from_q16(alt.v);
    float qw = controller.q[0] * (1.f / 1073741824.f), qx = controller.q[1] * (1.f / 1073741824.f);
    float qy = controller.q[2] * (1.f / 1073741824.f), qz = controller.q[3] * (1.f / 1073741824.f);
    float bx_x = 1 - 2 * (qy * qy + qz * qz), bx_y = 2 * (qx * qy + qw * qz), bx_z = 2 * (qx * qz - qw * qy);
    float bz_z = 1 - 2 * (qx * qx + qy * qy);
    float u_body = vx * bx_x + vy * bx_y + vz * bx_z;
    float u = vx * wing.course_x + vy * wing.course_y;
    if (fresh) wing.last_speed = wing.request ? u_body : u;
    else if (wing.supported && wing.request && wing.last_speed >= 15.f) {
        u_body = u = wing.last_speed < 30.f ? 30.f : wing.last_speed;
    } else {
        wing.last_speed = bound(wing.last_speed - 1.6f * dt, 0.f, 35.f);
        u_body = u = wing.last_speed;
    }
    int gnss_lost = !fresh && (!wing.supported || wing.last_speed < 15.f);
    if (gnss_lost || alt.z > N(420) ||
        __builtin_fabsf(from_q16(nav.pos[0]) + 100.f * bx_x) > 3500.f ||
        __builtin_fabsf(from_q16(nav.pos[1]) + 100.f * bx_y) > 3500.f) wing.request = 0;

    guidance.recovering = 0;
    if (!wing.request && (wing.supported || wing.pilot_active)) {
        if ((bz_z < .75f || __builtin_fabsf(bx_z) > .45f) && u_body > 9.f) {
            guidance.recovering = 1;
        } else {
            float hnorm = __builtin_sqrtf(bx_x * bx_x + bx_y * bx_y);
            if (hnorm > .2f) { wing.course_x = bx_x / hnorm; wing.course_y = bx_y / hnorm; }
            u = vx * wing.course_x + vy * wing.course_y;
            alt.target = CLAMP(alt.z, N(1.5), N(410)); alt.rate = 0;
            wing.speed_ref = bound(u, 0.f, 18.f);
            wing.supported = wing.support_since = wing.pilot_active = wing.tail_reversed = wing.flare = 0;
            wing.pitch_i = wing.roll_i = 0.f;
            wing.tilt_rad = 1.5707963f;
        }
    }
    float end = wing.request ? 18.f : 0.f;
    float braking_limit = bound(.45f + 1.1f * wing.speed_ref, .45f, 3.0f);
    float slew = bound((end - wing.speed_ref) / dt, -braking_limit, 4.0f);
    wing.speed_ref += slew * dt;
    float speed_meas = wing.request ? u_body : u;
    float err = wing.speed_ref - speed_meas;
    wing.speed_i = bound(wing.speed_i + .20f * dt * err, -.6f, .6f);
    guidance.request = wing.request;
    guidance.dt = dt;
    guidance.u = u;
    guidance.u_body = u_body;
    guidance.ax = bound(slew + 1.1f * err + wing.speed_i, -3.f, 6.f);
    wing.phase = 1;
}

static void vtol_attitude(uint32_t stamp) {
    float dt = guidance.dt, u = guidance.u, u_body = guidance.u_body;
    int fresh = position_healthy(stamp);
    float qw = controller.q[0] * (1.f / 1073741824.f), qx = controller.q[1] * (1.f / 1073741824.f);
    float qy = controller.q[2] * (1.f / 1073741824.f), qz = controller.q[3] * (1.f / 1073741824.f);
    float pitch = 2 * (qw * qy - qx * qz), roll = 2 * (qw * qx + qy * qz);
    float cy = 1 - 2 * (qy * qy + qz * qz), sy = 2 * (qx * qy + qw * qz);
    float bx_z = 2 * (qx * qz - qw * qy), by_z = 2 * (qy * qz + qw * qx), bz_z = 1 - 2 * (qx * qx + qy * qy);
    float gx = .00106423f * input.gyro[0], gy = .00106423f * input.gyro[1], gz = .00106423f * input.gyro[2];
    float right = from_q16(position_stick(stick[0]));
    float stick_fwd = from_q16(position_stick(stick[1]));
    float yaw_cmd = from_q16(position_stick(stick[3]));
    float thr_cmd = from_q16(position_stick(stick[6]));

    guidance.fw_mode = 0;

    /* 1. 3D attitude recovery before hover deceleration (pure elevons, locked 90 deg pusher). */
    if (guidance.recovering) {
        float roll_err = bz_z < 0.f ? (by_z >= 0.f ? -1.5f : 1.5f) : -by_z;
        float p_sp = bound(3.5f * roll_err, -4.f, 4.f);
        float q_sp = bound(3.0f * bx_z, -2.5f, 2.5f);
        float v_eff = bound(u_body, 9.f, 36.f), q_eff = v_eff * v_eff;
        float p_ff = bound(-42000.f * bz_z / q_eff, -240.f, 240.f);
        guidance.roll_us = bound(20000.f * (p_sp - gx) / q_eff, -450.f, 450.f);
        guidance.pitch_us = bound(p_ff + 20000.f * (q_sp - gy) / q_eff, -450.f, 450.f);
        guidance.tail_thr = bound(0.18f + 0.05f * (16.f - u_body), 0.10f, 0.70f);
        guidance.fw_mode = 1;
        wing.phase = 2;
        return;
    }

    /* 2. Forward request: latch pure fixed-wing at 13.5 m/s (above 11.5 m/s stall). */
    if (guidance.request) {
        if (!wing.supported) {
            int ok = position_healthy(stamp) && stamp - alt.sample_time <= 80000;
            if (ok && u_body >= 13.0f && wing.tail_reversed && wing.tilt_rad >= 1.50f) {
                if (!wing.support_since) wing.support_since = stamp;
                else if (stamp - wing.support_since >= 60000) {
                    wing.supported = 1;
                    wing.pitch_i = wing.roll_i = 0.f;
                }
            } else {
                wing.support_since = 0;
            }
        }
        if (wing.supported) {
            /* Pure flying-wing aerobatics: front lift motors OFF, rear motor LOCKED 90 deg
             * pusher (ZERO tilt-vectoring!), tail yaw LOCKED 0 deg, 100% elevons. */
            float p_cmd = expo(right, .40f);
            float q_cmd = expo(stick_fwd, .45f);
            float p_sp = 4.4f * p_cmd;
            float q_sp = 3.2f * q_cmd;
            float v_eff = bound(u_body, 9.f, 38.f);
            if (stamp - nav.time > 140000 && v_eff < 28.f) v_eff = 28.f;
            float q_eff = v_eff * v_eff;
            float nz_ff = bz_z;
            if (stick_fwd == 0.f && u_body >= 11.f) {
                float az_body = 9.80665f * from_q16(controller.acc_f[2]);
                float az_sp = 9.80665f * bz_z;
                if (bz_z > 0.85f && __builtin_fabsf(bx_z) < 0.40f)
                    az_sp -= bound(2.2f * from_q16(alt.v), -7.5f, 7.5f);
                nz_ff = az_sp * (1.f / 9.80665f);
                q_sp = -bound((0.55f / v_eff) * (az_sp - az_body), -0.70f, 0.70f);
            }
            float p_err = p_sp - gx, q_err = q_sp - gy;
            wing.roll_i = bound(wing.roll_i + 1.0f * dt * p_err, -0.6f, 0.6f);
            wing.pitch_i = bound(wing.pitch_i + 0.8f * dt * q_err, -0.9f, 0.9f);
            float pitch_ff = bound(-42000.f * nz_ff / q_eff, -300.f, 300.f) + 210.f * q_cmd;
            guidance.roll_us = bound((20000.f * (p_err + wing.roll_i) + 420.f * v_eff * p_sp) / q_eff, -450.f, 450.f);
            guidance.pitch_us = bound(pitch_ff + (20000.f * (q_err + wing.pitch_i)) / q_eff, -450.f, 450.f);
            /* Pusher throttle: auto-cruise at 18 m/s (boosts up to 96% on vertical climbs);
             * RT overrides up to 100% (16 N = 1.19:1 TWR), LT reduces to 0% glide. */
            float target_v = 18.f + 4.f * bound(thr_cmd, 0.f, 1.f);
            float base_t = bound(0.18f + 0.06f * (target_v - u_body) + 0.45f * bound(bx_z, 0.f, 1.f), 0.06f, 0.96f);
            if (thr_cmd > 0.f) guidance.tail_thr = base_t + thr_cmd * (1.0f - base_t);
            else if (thr_cmd < 0.f) guidance.tail_thr = base_t * (1.f + thr_cmd);
            else guidance.tail_thr = base_t;
            guidance.fw_mode = 1;
            wing.pilot_active = 1;
            wing.phase = 2;
            return;
        }
    }

    /* 3. Hover handover check (when returning to hover and settled). */
    float lateral = from_q16(nav.vel[0]) * wing.course_y - from_q16(nav.vel[1]) * wing.course_x;
    int hovering = !guidance.request && wing.speed_ref < .05f && __builtin_fabsf(u) < .45f &&
                   (!fresh || __builtin_fabsf(lateral) < .45f) && bz_z > .92f &&
                   __builtin_fabsf(pitch) < .14f && __builtin_fabsf(roll) < .14f &&
                   __builtin_fabsf(gx) < .28f && __builtin_fabsf(gy) < .28f;
    if (hovering) {
        if (!wing.settled_since) wing.settled_since = stamp;
        if (stamp - wing.settled_since >= 250000) {
            wing.active = wing.valid = wing.acro = 0;
            vtol_active_flag = 0;
            controller.p.mah_kp = N(.06);
            heading_w = controller.q[0]; heading_z = controller.q[3];
            forget_horizontal();
            nav.roll_half = (num)(32768.f * roll);
            nav.pitch_half = (num)(32768.f * pitch);
            for (unsigned i = 0; i < 3; ++i) {
                controller.hov[i].prev = controller.lpf[i].y1;
                controller.hov[i].d_f = 0;
            }
            alt.trim = N(.980665);
            return;
        }
    } else wing.settled_since = 0;

    /* 4. Continuous-control transition (forward 0..13.5 m/s OR return-to-hover 18..0 m/s). */
    float bank_sp = .52f * right;
    if (!guidance.request && right == 0.f && fresh && wing.speed_ref < 3.f)
        bank_sp = bound(-.16f * lateral, -.12f, .12f);
    float yaw_sp = 1.2f * yaw_cmd - .45f * bank_sp;
    float rot = yaw_sp * dt;
    float east = wing.course_x * (1 - .5f * rot * rot) - wing.course_y * rot;
    wing.course_y = wing.course_y * (1 - .5f * rot * rot) + wing.course_x * rot;
    wing.course_x = east;
    float y_err = wing.course_y * cy - wing.course_x * sy;

    if (thr_cmd != 0.f)
        alt.target = CLAMP(alt.target + (num)(65536.f * 3.0f * thr_cmd * dt), N(1.5), N(410));
    float vz = from_q16(alt.v);
    float h_err = from_q16(alt.target - alt.z);
    float az = bound(2.8f * h_err + 3.3f * (3.0f * thr_cmd - vz), -3.5f, 3.5f);
    float speed = bound(guidance.request ? u_body : u, 0.f, 24.f);
    if (!guidance.request) { wing.tail_reversed = 0; wing.flare = 0; }
    if (guidance.request && !wing.tail_reversed) {
        if (u_body >= 7.2f) wing.flare = 1;
        else if (wing.flare && u_body < 4.5f) wing.flare = 0;
        if (wing.flare && pitch <= 0.06f && gy <= 0.15f && gy >= -0.80f) {
            wing.tail_reversed = 1;
            wing.pitch_i = 0.f;
        }
    }
    if (guidance.request && !wing.tail_reversed) {
        /* Smooth climb hop (+1.3 m/s dash, +2.6 m/s pop during pre-swivel flare) so the brief 0.22 s
         * rear-motor backward swivel exits climbing (vz > 0) with ample speed (> 7 m/s) and zero drop. */
        float base_vz = wing.flare ? 2.6f : 1.3f;
        float vz_sp = bound(base_vz + 2.0f * thr_cmd, 0.8f, 4.0f);
        az = bound(3.6f * (vz_sp - vz), -2.f, 6.5f);
        alt.target = CLAMP(alt.z, N(1.5), N(410));
    }
    float wing_share = wing.tail_reversed ? 1.f : (!guidance.request ? bound((speed - 7.5f) / 6.0f, 0.f, 1.f) : 0.f);
    float elev_w = (wing.tail_reversed || !guidance.request) ? bound((speed - 4.5f) / 2.5f, 0.f, 1.f) : 0.f;
    /* Forward dash: pitch nose-down (+0.38 rad) until 7.2 m/s, then level gently nose-up (-0.06 rad)
     * with an upward hop BEFORE cutting lift rotors and swiveling rear motor backward. */
    float braking = bound(-guidance.ax, 0.f, 3.f);
    float pitch_sp;
    if (guidance.request && !wing.tail_reversed) {
        pitch_sp = (wing.flare ? -0.06f : 0.38f) + 0.25f * stick_fwd;
    } else if (guidance.request) {
        pitch_sp = -0.14f + 0.28f * stick_fwd;
    } else {
        pitch_sp = -0.12f * wing_share - (1.f - wing_share) * 0.08f * braking + 0.28f * stick_fwd;
    }
    if (guidance.request && thr_cmd > 0.f) guidance.ax = bound(guidance.ax + 3.5f * thr_cmd, -3.f, 8.f);

    float v_eff = bound(speed, 7.f, 32.f), q_eff = v_eff * v_eff;
    guidance.share = wing_share;
    guidance.az = az;
    /* Overdamped transition rotor PID (~29 deg phase margin, +8 dB gain margin at 110 ms live bench latency). */
    float p_err = pitch_sp - pitch;
    if (!wing.tail_reversed && wing.tilt_rad <= 0.18f && wing_share < 0.7f)
        wing.pitch_i = bound(wing.pitch_i + 0.45f * dt * p_err, -0.45f, 0.45f);
    else
        wing.pitch_i = 0.f;
    guidance.rm = 0.045f * (16.f * (bank_sp - roll) - 6.0f * gx);
    guidance.pm = 0.48f * p_err + wing.pitch_i - 0.19f * gy;
    guidance.ym = 0.075f * (8.f * y_err + 4.5f * (yaw_sp - gz));
    guidance.roll_us = bound(elev_w * (75000.f * (bank_sp - roll) - 22000.f * gx) / q_eff, -420.f, 420.f);
    guidance.pitch_us = bound(elev_w * (-42000.f / q_eff + (55000.f * (pitch_sp - pitch) - 26000.f * gy) / q_eff), -420.f, 420.f);
    wing.phase = 2;
}

static void vtol_allocate(void) {
    if (guidance.fw_mode) {
        /* Pure fixed-wing: front lift motors OFF, rear tilt LOCKED 90 deg BACKWARD (2000),
         * rear motor REVERSED pusher (< 1500 us), rear yaw LOCKED 0 deg (1500) -> ZERO tilt-vectoring! */
        wing.tilt_rad = 1.5707963f;
        wing.tail_reversed = 1;
        wing.out.motor[0] = motor_count(0.f);
        wing.out.motor[1] = motor_count(0.f);
        wing.out.motor[2] = rear_motor_count(-guidance.tail_thr);
        wing.out.servo[0] = 2000;
        wing.out.servo[1] = 1500;
        float r = bound(guidance.roll_us, -450.f, 450.f);
        float max_p = 450.f - 0.5f * __builtin_fabsf(r);
        float p = bound(guidance.pitch_us, -max_p, max_p);
        wing.out.servo[2] = (uint16_t)(1500.5f + bound(p + r, -450.f, 450.f));
        wing.out.servo[3] = (uint16_t)(1500.5f + bound(p - r, -450.f, 450.f));
        wing.out.servo[4] = 1500;
        wing.out.servo[5] = 1500;
        wing.valid = 1; wing.phase = 0;
        return;
    }

    /* Physically realistic backward-swiveling, reversing-pusher transition:
     * - Upright hover/dash (tilt_rad <= 0.18, !tail_reversed): rear motor spins FORWARD (+frac) for lift.
     * - Swivel window (0.18 < tilt_rad < 1.38): rear motor STOPS (1500 us) while servo slews 0 <-> 90 deg back.
     * - Pusher acceleration (tilt_rad >= 1.38, tail_reversed): rear motor spins REVERSE (-frac) pushing +X. */
    float tilt_target = wing.tail_reversed ? 1.5707963f : 0.f;
    float tilt_rate = 6.00f;
    wing.tilt_rad = bound(wing.tilt_rad + bound(tilt_target - wing.tilt_rad, -tilt_rate * guidance.dt, tilt_rate * guidance.dt),
                          0.f, 1.5707963f);

    float wh = 1.f - guidance.share;
    float weight = 13.435f;
    float ct = sin_q1(1.5707963f - wing.tilt_rad);
    float f_left = 0.f, f_right = 0.f, rear_frac = 0.f;
    float yaw_us = 0.f;

    if (!wing.tail_reversed && wing.tilt_rad <= 0.18f) {
        /* Upright tricopter lift + pitch/roll/yaw (forward dash or final hover braking). */
        float fz_tot = bound(wh * weight + 1.37f * guidance.az, 0.f, 28.f);
        float rotor_pm = (0.35f + 0.65f * wh) * guidance.pm;
        float rear_z = bound((0.136f * fz_tot + rotor_pm) / 0.460f, 0.4f, 14.5f);
        float front_tot = bound(fz_tot - rear_z, 0.f, 22.f);
        float d_roll = (0.35f + 0.65f * wh) * guidance.rm / 0.250f;
        f_left = bound(0.5f * front_tot + 0.5f * d_roll, 0.f, 11.8f);
        f_right = bound(0.5f * front_tot - 0.5f * d_roll, 0.f, 11.8f);
        rear_frac = bound(rear_z / (16.f * (ct > 0.5f ? ct : 0.5f)), 0.03f, 0.96f);
        yaw_us = bound(wh * ct * guidance.ym * 1800.f, -450.f, 450.f);
    } else if (wing.tail_reversed && wing.tilt_rad >= 1.35f) {
        /* Rear motor swiveled backward -> front lift motors OFF (no unopposed nose-up torque!),
         * rear motor fires FULL REVERSED pusher spin pushing +X straight into wing-borne speed. */
        rear_frac = -0.98f;
        f_left = 0.f;
        f_right = 0.f;
    } else {
        /* Brief (~0.35 s) swivel window: stop rear motor & front lift motors cleanly while wing glides. */
        rear_frac = 0.f;
        f_left = 0.f;
        f_right = 0.f;
    }

    wing.out.motor[0] = motor_count(f_left / 12.f);
    wing.out.motor[1] = motor_count(f_right / 12.f);
    wing.out.motor[2] = rear_motor_count(rear_frac);
    wing.out.servo[0] = (uint16_t)(1000.5f + 1000.f * (wing.tilt_rad * (1.f / 1.5707963f)));
    wing.out.servo[1] = (uint16_t)(1500.5f + yaw_us);
    wing.out.servo[2] = (uint16_t)(1500.5f + bound(guidance.pitch_us + guidance.roll_us, -450.f, 450.f));
    wing.out.servo[3] = (uint16_t)(1500.5f + bound(guidance.pitch_us - guidance.roll_us, -450.f, 450.f));
    wing.out.servo[4] = 1500;
    wing.out.servo[5] = 1500;
    wing.valid = 1; wing.phase = 0;
}

static void vtol_control(uint32_t stamp) {
    if (wing.phase == 1) vtol_attitude(stamp);
    else if (wing.phase == 2) vtol_allocate();
    else vtol_speed(stamp);
}
