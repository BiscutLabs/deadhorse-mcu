#include <vpi_user.h>
#include <stdio.h>
#include <stdlib.h>

/* Public ports of the production-emitted SocResetDomains. Each vector settles
 * fully before sampling. No clock transition is needed for the first reset. */
typedef struct {
    int main, aon, cold, warm, permit, cold_expected, warm_expected;
} Step;
static Step steps[128];
static unsigned count, at;
static void add(int m, int a, int c, int w, int p, int x, int y) {
    steps[count++] = (Step){m,a,c,w,p,x,y};
}
static vpiHandle port(const char *name) {
    char full[128];
    snprintf(full,sizeof(full),"SocResetDomains.%s",name);
    vpiHandle h=vpi_handle_by_name(full,0);
    if (!h) { vpi_printf("FAIL missing %s\n",full); vpi_control(vpiFinish,1); }
    return h;
}
static void put(const char *name,int bit) {
    s_vpi_value v={.format=vpiIntVal}; v.value.integer=bit;
    vpi_put_value(port(name),&v,0,vpiNoDelay);
}
static int matches(const char *name,int bit) {
    if(bit<0) return 1;
    s_vpi_value v={.format=vpiScalarVal}; vpi_get_value(port(name),&v);
    return v.value.scalar==(bit?vpi1:vpi0);
}
static PLI_INT32 drive(p_cb_data cb);
static PLI_INT32 sample(p_cb_data cb) {
    Step s=steps[at];
    if(!matches("released_coldMainHandoff",s.cold_expected) ||
       !matches("released_warmMainHandoff",s.warm_expected)) {
        vpi_printf("FAIL handoff vector %u\n",at); vpi_control(vpiFinish,1); return 0;
    }
    if(++at==count) {vpi_printf("PASS handoff %u vectors\n",count);vpi_control(vpiFinish,0);return 0;}
    s_vpi_time t={.type=vpiSimTime,.low=1};
    s_cb_data next={.reason=cbAfterDelay,.cb_rtn=drive,.time=&t};
    vpi_register_cb(&next);return 0;
}
static PLI_INT32 drive(p_cb_data cb) {
    Step s=steps[at];
    put("mainClock",s.main);put("aonClock",s.aon);put("sourceClock",0);put("scanClock",0);
    put("cold_n",s.cold);put("warm_n",s.warm);put("pin_n",1);
    put("mainQualified",s.permit);put("aonQualified",1);
    s_vpi_time t={.type=vpiSimTime};
    s_cb_data next={.reason=cbReadOnlySynch,.cb_rtn=sample,.time=&t};
    vpi_register_cb(&next);return 0;
}
static PLI_INT32 start(p_cb_data cb) {
    int phase=atoi(getenv("T44_PARKED_HIGH"));
    add(phase,0,1,1,1,-1,-1);add(phase,0,0,0,1,0,0);
    add(0,0,0,0,1,0,0);add(0,0,1,1,1,0,0);
    for(int i=0;i<16;i++){add(0,1,1,1,1,0,0);add(0,0,1,1,1,0,0);}
    add(1,0,1,1,1,0,0);add(0,0,1,1,1,0,0);
    add(1,0,1,1,1,0,0);add(0,0,1,1,1,1,1);
    add(0,0,1,1,0,1,1);
    add(1,0,1,1,0,1,1);add(0,0,1,1,0,1,1);
    add(1,0,1,1,0,1,0);add(0,0,1,1,1,1,0);
    add(1,0,1,1,1,1,0);add(0,0,1,1,1,1,0);
    add(1,0,1,1,1,1,0);add(0,0,1,1,1,1,1);
    add(1,0,1,1,1,1,1);add(1,0,1,0,1,1,0);
    add(1,0,1,1,1,1,0);add(1,0,0,1,1,0,0);
    return drive(0);
}
static void setup(void) {s_cb_data cb={.reason=cbStartOfSimulation,.cb_rtn=start};vpi_register_cb(&cb);}
void (*vlog_startup_routines[])(void)={setup,0};
