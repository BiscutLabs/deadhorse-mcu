/* Build the shared controller once. Active conversion uses the identical sensor
 * stages without running an unrelated hover mixer whose outputs are discarded. */
#include "../loop-measurement/src/control_step.c"

void vtol_observe(const inputs_t *in,state_t *s) {
    num gyro[3],accel[3];
    stage_imu_scale(in,s,gyro,accel);
    stage_filters(s,gyro,accel);
    stage_estimator(s,gyro,accel);
}
