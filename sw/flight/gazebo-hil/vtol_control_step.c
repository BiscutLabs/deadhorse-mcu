/* Build the shared controller once. Active conversion uses the identical sensor
 * stages without running an unrelated hover mixer whose outputs are discarded. */
#include "../loop-measurement/src/control_step.c"

void vtol_observe(const inputs_t *in,state_t *s) {
    num gyro[3],accel[3];
    stage_imu_scale(in,s,gyro,accel);
    stage_filters(s,gyro,accel);
    stage_estimator(s,gyro,accel);
}

void unalaska_observe_and_rate(const inputs_t *in,state_t *s,num tq[3]) {
    num gyro[3],accel[3],sp[3];
    stage_imu_scale(in,s,gyro,accel);
    stage_filters(s,gyro,accel);
    stage_estimator(s,gyro,accel);
    stage_attitude(s,in,sp);
    stage_rate_hover(s,sp,gyro,tq);
}
