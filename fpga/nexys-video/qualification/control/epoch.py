"""Prove the routed main reset owner cannot clock low inside an active reset epoch."""
import argparse
from collections import deque
from graphlib import TopologicalSorter
from pathlib import Path

ROOT = "core/soc/resetDomains/released_warmMain_r/"
AON = "core/soc/resetDomains/released_consumerAon_aonConsumerRelease/release_stage_1_reg/Q"
DEBUG = "core/soc/digital/subsystem/"
COLD = "core/soc/por/released_reg/Q"
PERMISSION = DEBUG + "oscillator/control/permission_reg/Q"
PORTS = {COLD, "button[0].stable_reg/Q", PERMISSION,
         DEBUG + "channels_0/channel/held_reg/Q", DEBUG + "channels_1/channel/held_reg/Q",
         DEBUG + "bist/hold_reg/Q", DEBUG + "debugger/dm/i_dm_csrs/dmcontrol_q_reg[ndmreset]/Q"}


def derive(rows):
    registers = {r[1]:r[2:] for r in rows if r[0]=="REG"}
    wires = {r[1]:r[2] for r in rows if r[0]=="WIRE"}
    starts = {r[1]:r[2] for r in rows if r[0]=="INIT"}
    tables = {r[1]:r[2:] for r in rows if r[0]=="LUT"}
    constants = {r[1]:r[2] for r in rows if r[0]=="CONST"}
    leaves, ordered, visited = set(), [], set()
    def visit(q):
        if q in visited:
            return
        visited.add(q)
        if q in PORTS:
            leaves.add(q)
        elif q in tables:
            for x in tables[q][2:]:
                visit(x)
        elif q in registers:
            if registers[q][0]!="FDCE" or registers[q][1] not in {"main8","aon"} or registers[q][3] not in {"","0","1'b0"}:
                raise ValueError("Unsupported live-epoch register "+q)
            if starts.get(q) not in {"1'b0","0"}:
                raise ValueError("Unverified Artix-7 initial state at "+q)
            for k in ("D","CE","CLR"):
                visit(wires[q[:-1]+k])
        elif q not in constants:
            raise ValueError("Unsupported or unmodeled epoch source "+q)
        ordered.append(q)
    root=ROOT+"second_reg/Q"
    first=ROOT+"first_reg/Q"
    visit(root)
    if leaves!=PORTS or first not in visited or AON not in visited:
        raise ValueError("Missing live-epoch source or unexpected topological bypass")
    regs=sorted(q for q in visited if q in registers and q not in leaves)
    # The cone walk traverses register inputs to collect the complete state.
    # During evaluation, current register outputs are already known. Order
    # only combinational dependencies before generating the next-state logic.
    ordered = list(TopologicalSorter({q: tables[q][2:] if q in tables else ()
                                      for q in ordered}).static_order())
    names={q:"v"+str(i) for i,q in enumerate(ordered)}
    pure={q for q in visited if q in constants or q in leaves}
    for q in ordered:
        if q in tables and all(x in pure for x in tables[q][2:]):
            pure.add(q)
    boundary={x for q in ordered if q in tables and q not in pure for x in tables[q][2:] if x in pure}
    for q in regs:
        boundary.update(wires[q[:-1]+p] for p in ("D","CE","CLR") if wires[q[:-1]+p] in pure)
    inputs=sorted(leaves)
    program=["def evaluate(state, inputs):"]
    for idx,q in enumerate(regs):
        program.append(f"    {names[q]} = (state >> {idx}) & 1")
    for idx,q in enumerate(inputs):
        program.append(f"    {names[q]} = (inputs >> {idx}) & 1")
    for q in ordered:
        if q in constants:
            program.append(f"    {names[q]} = {int(constants[q]=='VCC')}")
        if q in tables:
            family,init,*sources=tables[q]
            if family!="LUT"+str(len(sources)) or not 1<=len(sources)<=6:
                raise ValueError("Unsupported owner LUT "+q)
            idx=" + ".join(f"({names[x]} << {i})" for i,x in enumerate(sources))
            table=int(init.split("'h")[1],16)
            program.append(f"    {names[q]} = ({table} >> ({idx})) & 1")
    def pack(expressions):
        return " + ".join(f"(({bit}) << {i})" for i,bit in enumerate(expressions))
    clear=pack(names[wires[q[:-1]+"CLR"]] for q in regs)
    updated=pack(f"{names[wires[q[:-1]+'D']]} if {names[wires[q[:-1]+'CE']]} else {names[q]}" for q in regs)
    signature=pack(names[q] for q in sorted(boundary))
    program.append(f"    return {clear}, {updated}, {signature}")
    scope={}
    # Only generated variable numbers and parsed integers enter this program.
    exec("\n".join(program),{},scope)
    evaluate=scope["evaluate"]
    samples={}
    for bits in range(1<<len(inputs)):
        samples.setdefault(evaluate(0,bits)[2], bits)
    main=sum(1<<i for i,q in enumerate(regs) if registers[q][1]=="main8")
    aon=((1<<len(regs))-1)^main
    return evaluate, tuple(samples.values()), regs, main, aon, inputs


def explore(rows,negative=False):
    evaluate, samples, regs, main, aon, ports=derive(rows)
    first_bit=1<<regs.index(ROOT+"first_reg/Q")
    root_bit=1<<regs.index(ROOT+"second_reg/Q")
    permission=1<<ports.index(PERMISSION)
    cold=1<<ports.index(COLD)
    seen={0}
    queue=deque([0])
    released=False
    while queue:
        state=queue.popleft()
        for bits in samples:
            # Asynchronous assertions propagate to quiescence before a clock event.
            # They can only clear a bit, so this loop terminates in at most N changes.
            settled=state
            while True:
                clear, data, _signature=evaluate(settled,bits)
                new=settled & ~clear
                if new==settled:
                    break
                settled=new
            if negative and not bits & permission:
                data &= ~first_bit
            if settled & root_bit:
                released=True
                if not settled & first_bit:
                    return False,len(seen)
            if not bits & cold and settled & root_bit:
                raise ValueError("Routed cold input failed to clear the main root")
            for edges in (0,main,aon,main|aon):
                nxt=(settled & ~edges) | (data & edges & ~clear)
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
    if not released:
        raise ValueError("Main root was never active")
    return True,len(seen)


def main():
    args=argparse.ArgumentParser()
    args.add_argument("logic",type=Path)
    path=args.parse_args().logic
    rows=[s.split("\t") for s in path.read_text().splitlines()]
    passed,states=explore(rows)
    caught,negative_states=explore(rows,negative=True)
    if not passed or caught:
        raise ValueError("Live main root property or its negative control failed")
    print(f"Routed owner proof explored {states} reachable states; early authorization loss fault detected after {negative_states} states.")


if __name__=="__main__":
    main()
