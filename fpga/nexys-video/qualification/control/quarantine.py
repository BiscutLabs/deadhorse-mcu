"""Verify reset-owner topology and the timed clearing of every AON control sink."""
import csv

import epoch


def validate(logic, report):
    wires={r[1]:r[2] for r in logic if r[0]=="WIRE"}
    nodes={r[1]:r[2:] for r in logic if r[0]=="REG"}
    tables={r[1]:r[2:] for r in logic if r[0]=="LUT"}
    constants={r[1]:r[2] for r in logic if r[0]=="CONST"}
    starts={r[1]:set(r[2:]) for r in logic if r[0]=="STARTS"}
    handoff="core/soc/resetDomains/released_warmMainHandoff_releasedOnFall_reg"
    root=epoch.ROOT+"second_reg"
    work="core/soc/digital/subsystem/fromMain_s"
    idle="core/soc/digital/subsystem/oscillator_coreIdle_s"
    cold="core/soc/resetDomains/released_coldMain_r/"
    consumer="core/soc/digital/subsystem/mainUp_mainConsumerRelease/"
    def const(c,p):
        return constants.get(wires[c+"/"+p])=="VCC"
    def fdce(c,clock,negative=False):
        kind,domain,_async,polarity=nodes[c+"/Q"]
        return (kind=="FDCE" and domain==clock and const(c,"CE") and
                polarity in ({"1'b1","1"} if negative else {"","0","1'b0"}))
    def inverse(pin,q):
        return tables.get(wires[pin])==["LUT1","2'h1",q]
    def shared_clear_pair(a,b):
        return (fdce(a,"main8") and fdce(b,"main8") and wires[b+"/D"]==a+"/Q"
                and wires[a+"/CLR"]==wires[b+"/CLR"])
    if not (fdce(handoff,"main8",negative=True) and const(handoff,"D") and inverse(handoff+"/CLR",root+"/Q")):
        raise ValueError("Unverified falling-edge reset handoff")
    for a,b,clr in ((cold+"first_reg",cold+"second_reg",epoch.COLD),
                    (consumer+"release_stage_0_reg",consumer+"release_stage_1_reg",handoff+"/Q")):
        if not shared_clear_pair(a,b) or not const(a,"D") or not inverse(a+"/CLR",clr):
            raise ValueError("Unverified monotonic reset distributor "+b)
    if not shared_clear_pair(epoch.ROOT+"first_reg",root):
        raise ValueError("Unverified qualified main root pairing")
    reference, count = epoch.explore(logic)
    fault, fault_count = epoch.explore(logic,negative=True)
    if not reference or fault:
        raise ValueError("Routed live-epoch proof or its fault control failed")
    stages={g+"/"+s for g in (work,idle) for s in ("metastable_reg","stable_reg")}
    debug=epoch.DEBUG+"debugger/dm/i_dm_csrs/dmcontrol_q_reg[ndmreset]/C"
    for g in (work,idle):
        pre=g+"/metastable_reg"
        post=g+"/stable_reg"
        if (not inverse(pre+"/CLR",epoch.AON) or wires[post+"/CLR"]!=wires[pre+"/CLR"]
            or wires[post+"/D"]!=pre+"/Q" or debug in starts[pre+"/D"]):
            raise ValueError("Debug reset is not a distinct quarantine path for "+g)
    with (report/"levels"/"quarantine.tsv").open() as stream:
        times=list(csv.DictReader(stream,delimiter="\t"))
    if {r["stage"] for r in times}!=stages:
        raise ValueError("Incomplete reset quarantine stages")
    sinks={(r["stage"],r["endpoint"]) for r in times}
    expected={(s,p,str(i),t) for s,p in sinks for i in range(6) for t in ("min","max")}
    observed={(r["stage"],r["endpoint"],r["phase"],r["delay"]) for r in times}
    if observed!=expected or len(observed)!=len(times):
        raise ValueError("Incomplete reset quarantine phase timing")
    for r in times:
        if r["exception"] or (r["source_clock"],r["destination_clock"])!=("main8","aon"):
            raise ValueError("Unexpected exception or clock in reset quarantine")
    (report/"levels"/"epoch-result.txt").write_text(
        f"Exhaustive routed owner states {count}. Fault detected after {fault_count} states. "
        f"Timed {len(sinks)} stage-to-sink paths in all six main phases.\n")
    return {g:[r for r in times if r["stage"].startswith(g+"/") and float(r["slack"])<0]
            for g in (idle,work)}
