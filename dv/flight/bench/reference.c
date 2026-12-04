#include <stdio.h>
#include "control.h"
#ifndef FRAME_COUNT
#define FRAME_COUNT 6
#endif

int main(int argc, char **argv) {
    if (argc > 2) return 2;
    FILE *trace = argc == 2 ? fopen(argv[1], "wb") : NULL;
    if (argc == 2 && !trace) return 1;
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
    for (int n=0;n<FRAME_COUNT;++n) {
        for (int axis=0;axis<3;++axis) in.gyro[axis] = (n%6)*8-axis*15;
        control_step(&in,&state,&out);
        for(int i=0;i<3;++i) digest=digest*31+out.motor[i];
        for(int i=0;i<6;++i) digest=digest*31+out.servo[i];
        if (trace) {
            for (unsigned shift = 0; shift < 32; shift += 8)
                if (fputc((digest >> shift) & 255, trace) == EOF) return 1;
        }
    }
    if (trace && fclose(trace)) return 1;
    printf("%u\n",digest);
}
