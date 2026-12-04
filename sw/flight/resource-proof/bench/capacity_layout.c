/* Link-only candidate state. No navigation, protocol or failsafe code. */
#include <stdint.h>
#ifdef USE_UPPER
#define PLACE(name) __attribute__((section(".fpga_runtime." #name)))
#else
#define PLACE(name)
#endif

struct assist_state {
    int32_t altitude_cm, vertical_speed_cms, accel_bias, baro_zero, innovation, integrator;
    int32_t home_lat_e7, home_lon_e7, home_alt_cm;
    uint32_t home_valid, rc_stamp, gps_stamp, imu_stamp, armed_flags;
};
struct waypoint { int32_t latitude_e7, longitude_e7, altitude_cm; uint16_t dwell_s, flags; };
struct fix { uint32_t time_us; int32_t position_cm[3], velocity_cms[3]; };
struct vertex { int32_t east_cm, north_cm; };
struct assist_state assist PLACE(assist);
struct waypoint waypoints[64] PLACE(waypoints);
struct fix fixes[32] PLACE(fixes);
struct vertex fence[16] PLACE(fence);
uint8_t crsf_scratch[64] PLACE(crsf_scratch);
uint8_t ubx_scratch[128] PLACE(ubx_scratch);
uint8_t telemetry_pages[2][128] PLACE(telemetry_pages);
