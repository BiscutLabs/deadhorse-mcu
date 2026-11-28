#include <vpi_user.h>
#include <stdlib.h>
#include <stdio.h>

/* Drive only emitted public ports. No HDL testbench or internal-state force. */
typedef struct { int clock, reset, expected; } Step;
static const Step steps[] = {
  {0,1,-1}, {0,0,0}, {0,1,0}, {0,1,0}, {1,1,0}, {0,1,0}, {1,1,1},
  {1,0,0}, {1,1,0}, {1,1,0}, {0,1,0}, {1,1,0}, {0,1,0}, {1,1,1}
};
static vpiHandle clock_pin, reset_pin, output_pin;
static unsigned index_now;
static PLI_INT32 drive(p_cb_data cb);

static PLI_INT32 observe(p_cb_data cb) {
  (void)cb;
  s_vpi_value value = { .format=vpiVectorVal };
  vpi_get_value(output_pin, &value);
  int expected = steps[index_now].expected;
  if (expected >= 0 && ((value.value.vector[0].bval & 1) ||
      ((value.value.vector[0].aval & 1) != expected))) {
    vpi_printf("FAIL RESET_START step=%u expected=%d aval=%u bval=%u\n", index_now,
      expected, value.value.vector[0].aval, value.value.vector[0].bval);
    vpi_control(vpiFinish, 1); return 0;
  }
  if (++index_now == sizeof(steps)/sizeof(steps[0])) {
    vpi_printf("PASS RESET_START cold-no-clock and stopped-high assertion, exact release depth\n");
    vpi_control(vpiFinish, 0); return 0;
  }
  s_vpi_time delay = { .type=vpiSimTime, .high=0, .low=1 };
  s_cb_data next = { .reason=cbAfterDelay, .cb_rtn=drive, .time=&delay };
  vpi_register_cb(&next); return 0;
}

static void put(vpiHandle pin, int bit) {
  s_vpi_value value = { .format=vpiIntVal }; value.value.integer=bit;
  vpi_put_value(pin, &value, 0, vpiForceFlag);
}

static PLI_INT32 drive(p_cb_data cb) {
  (void)cb;
  put(clock_pin, steps[index_now].clock); put(reset_pin, steps[index_now].reset);
  s_vpi_time zero = { .type=vpiSimTime, .high=0, .low=0 };
  s_cb_data sample = { .reason=cbReadOnlySynch, .cb_rtn=observe, .time=&zero };
  vpi_register_cb(&sample); return 0;
}

static PLI_INT32 start(p_cb_data cb) {
  (void)cb;
  const char *top=getenv("T44_RESET_TOP"); char name[256];
  if (!top) {vpi_printf("FAIL RESET_START missing top\n");vpi_control(vpiFinish,1);return 0;}
  snprintf(name,sizeof(name),"%s.clk",top);clock_pin=vpi_handle_by_name(name,0);
  snprintf(name,sizeof(name),"%s.parent_n",top);reset_pin=vpi_handle_by_name(name,0);
  snprintf(name,sizeof(name),"%s.released",top);output_pin=vpi_handle_by_name(name,0);
  if (!clock_pin || !reset_pin || !output_pin) {
    vpi_printf("FAIL RESET_START missing public port\n");vpi_control(vpiFinish,1);return 0;
  }
  return drive(0);
}

static void register_start(void) {
  s_cb_data cb = { .reason=cbStartOfSimulation, .cb_rtn=start };
  vpi_register_cb(&cb);
}
void (*vlog_startup_routines[])(void) = {register_start,0};
