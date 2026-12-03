#include <stdio.h>
#include "control.h"

int main(void) {
    state_t state;
    inputs_t in = {0};
    outputs_t out;
    ctrl_init(&state);
    in.accel[2] = 2048;
    in.att_cmd[0] = Q(1);
    in.thrust = N(0.45);
    in.airspeed = N(12);
    in.trans = N(0.5);
    uint32_t digest=0;
    for (int n=0;n<6;++n) {
        for (int axis=0;axis<3;++axis) in.gyro[axis] = n*8-axis*15;
        control_step(&in,&state,&out);
        for(int i=0;i<3;++i) digest=digest*31+out.motor[i];
        for(int i=0;i<6;++i) digest=digest*31+out.servo[i];
    }
    printf("%u\n",digest);
}
