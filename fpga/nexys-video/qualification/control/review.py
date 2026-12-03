"""Publish only identities independently matched to the newly routed evidence."""
import csv
import json
from pathlib import Path
import check as fifo
import quarantine


def critical_rows(path):
    source_clock = destination_clock = None
    rows = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("Source Clock:"):
            source_clock = line.split(":", 1)[1].strip()
        if line.startswith("Destination Clock:"):
            destination_clock = line.split(":", 1)[1].strip()
        parts = line.split()
        if len(parts) < 5 or not parts[0].isdigit() or parts[2] != "Critical":
            continue
        if not source_clock or not destination_clock:
            raise ValueError("Critical row without both clock domains")
        row = (source_clock, destination_clock, parts[1], parts[-2], parts[-1])
        if row in rows:
            raise ValueError(f"Duplicate critical identity {row}")
        rows.add(row)
    return rows


def read_table(path):
    with path.open(encoding="utf-8") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def level_rows(report, inventory):
    # A level gets a phase-timed disposition only when first and second stages pass
    # both transitions at both corners, including reset-assertion propagation.
    timing = read_table(report / "levels" / "directional.tsv")
    logic = [s.split("\t") for s in (report / "levels" / "logic.tsv").read_text().splitlines()]
    wires = {r[1]:r[2] for r in logic if r[0]=="WIRE"}
    nodes = {r[1]:r[2:] for r in logic if r[0]=="REG"}
    fan = {r[1]:r[2:] for r in logic if r[0]=="FAN"}
    constants = {r[1]:r[2] for r in logic if r[0]=="CONST"}
    lookup_tables = {r[1]:r[2:] for r in logic if r[0]=="LUT"}
    starts = {r[1]:set(r[2:]) for r in logic if r[0]=="STARTS"}
    quarantine_misses = quarantine.validate(logic, report)
    approved = set()
    withheld = {}
    # All data-input report classes must match this inventory. Assess only the
    # four interdomain level synchronizers and the two clock-control levels.
    S = "core/soc/digital/subsystem/"
    groups = {
        S+"gpio/w/peerUp_s": ("aon","main8","CDC-11"),
        S+"fromMain_s": ("main8","aon","CDC-10"),
        S+"haltLite_q": ("main8","aon","CDC-10"),
        S+"oscillator_coreIdle_s": ("main8","aon","CDC-10"),
        "core/soc/clocks/executor/gate/valid": ("aon","main8","CDC-1"),
        S+"debugger_ndmAck_q": ("aon","main8","CDC-11"),
        S+"liteResetSeen_q": ("aon","main8","CDC-10"),
    }
    for name,(source,destination,rule) in groups.items():
        first = name+"/metastable_reg"
        second = name+"/stable_reg"
        pin = first+"/D"
        identities = [r for r in inventory if r[4]==pin]
        if not identities:
            continue
        if any(r[:3]!=(source,destination,rule) or r[3] not in starts[pin] for r in identities):
            raise ValueError("Unexpected level identity at "+pin)
        if (nodes[first+"/Q"][:3] != ["FDCE",destination,"1"] or
            nodes[second+"/Q"][:3] != ["FDCE",destination,"1"] or
            fan[first+"/Q"] != [second+"/D"] or
            wires[first+"/CLR"] != wires[second+"/CLR"]):
            raise ValueError("Unexpected synchronization structure at "+name)
        if any(constants.get(wires[c+"/CE"])!="VCC" for c in (first,second)):
            raise ValueError("Unexpected receiver clock enable at "+name)
        if name in (S+"debugger_ndmAck_q",S+"gpio/w/peerUp_s"):
            release="core/soc/resetDomains/released_consumerAon_aonConsumerRelease/release_stage_1_reg/Q"
            if wires[first+"/D"]!=release or wires[second+"/D"]!=first+"/Q":
                raise ValueError("Release level is no longer a direct two-flop chain")
        gate = name=="core/soc/clocks/executor/gate/valid"
        if gate:
            permission=S+"oscillator/control/permission_reg/Q"
            clear="core/soc/clocks/executor/dividedClear_s/stable_reg/Q"
            # Vivado duplicates the active-low reset inverter for local routing.
            # Each primitive must implement exactly NOT of the same release flop.
            reset_signature = ["LUT1","2'h1","core/soc/resetDomains/released_coldMain_r/second_reg/Q"]
            for q in (clear[:-1]+"CLR",first+"/CLR",second+"/CLR"):
                if lookup_tables.get(wires[q]) != reset_signature:
                    raise ValueError("Unexpected gate permission reset source or polarity at "+q)
            if nodes[clear][1]!=destination:
                raise ValueError("Local flush is on a different clock")
            for stage,datum in ((first,permission),(second,first+"/Q")):
                family,table,*ins=lookup_tables[wires[stage+"/D"]]
                if family!="LUT2" or set(ins)!={clear,datum}:
                    raise ValueError("Unrecognized gate permission cone")
                truth=int(table.split("'h")[1],16)
                for index in range(4):
                    values={q:(index>>i)&1 for i,q in enumerate(ins)}
                    if ((truth>>index)&1)!=(values[datum] and not values[clear]):
                        raise ValueError("Incorrect gate permission flush polarity")
            fifo.quality(permission[:-1]+"C",pin,"max","cross")
        misses = list(quarantine_misses.get(name, ()))
        for stage in (first,second):
            target = stage+"/D"
            start_clocks = {nodes[k[:-1]+"Q"][1] for k in starts[target]} if target in starts else {destination}
            for clock in start_clocks:
                paths = [r for r in timing if r["endpoint"]==target and r["source_clock"]==clock]
                expected = {(arcs, str(phase), edge, delay) for arcs in ("false","true")
                            for phase in range(6) for edge in ("rise","fall") for delay in ("min","max")}
                observed = {(r["arcs"],r["phase"],r["transition"],r["delay"]) for r in paths}
                if observed != expected or len(paths)!=len(expected):
                    raise ValueError("Incomplete phase/edge timing at "+target)
            for record in (r for r in timing if r["endpoint"]==target):
                if record["exception"] or record["to_clock"]!=destination:
                    raise ValueError("Wrong timing domain or exception at "+target)
                if float(record["slack"])<0:
                    # The locally clocked mask must meet full setup/hold. Only
                    # the sole remote level may arrive inside first-stage hold.
                    intended_async_hold = (gate and stage==first and
                        record["delay"]=="min" and record["source_clock"]==source and
                        record["startpoint"]==permission[:-1]+"C")
                    if not intended_async_hold:
                        misses.append(record)
        if misses:
            withheld[name]=min(misses,key=lambda v:float(v["slack"]))
        else:
            approved.update(identities)
    (report/"withheld-levels.json").write_text(json.dumps(withheld,indent=2)+"\n")
    return approved


def main():
    report = fifo.evidence_dir.parent
    inventory = critical_rows(fifo.evidence_dir / "fresh-cdc.rpt")
    reviewed, _critical = fifo.find_rows()
    covered = {(sc,dc,rule,src,dst) for _,_,_,sc,dc,rule,src,dst in reviewed}
    raw = read_table(report/"warm"/"directional.tsv")
    if json.loads((report/"warm"/"validated.json").read_text())["status"]!="pass":
        raise ValueError("Warm reset qualification did not pass")
    domains = {(r["clock"],r["to_clock"],"CDC-7",r["source"],r["endpoint"]) for r in raw}
    covered.update(domains & inventory)
    covered.update(level_rows(report,inventory))
    if not covered.issubset(inventory):
        raise ValueError("Qualification identity absent from the checkpoint CDC report")
    (report/"accepted.json").write_text(json.dumps(sorted(covered),indent=2)+"\n")
    print(len(covered), "fully verified identities")


if __name__=="__main__":
    main()
