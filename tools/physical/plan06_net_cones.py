"""Trace a ranked net to observed logic terminals in the D122 physical catalog."""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
import hashlib
import json
from pathlib import Path
import re

RESET_CLASSES_SHA = "42d2b55f571bad0d55803e9c42b4672c426fc30bbb33316f55a6ac783a7c23d1"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--catalog",required=True,type=Path)
    ap.add_argument("--ids",required=True,type=int,nargs="+")
    ap.add_argument("--output",required=True,type=Path)
    a=ap.parse_args()
    receipt=json.loads((a.catalog/"result.json").read_bytes())
    netfile=a.catalog/"nets.jsonl.gz"
    terms=a.catalog/"terminals.tsv.gz"
    if digest(netfile)!=receipt["nets_sha256"] or digest(terms)!=receipt["terminals_sha256"]:
        raise ValueError("Catalog does not match its input receipt")
    reset_classes=a.catalog.parent/"round2-input03/reset-classes.tsv"
    if digest(reset_classes)!=RESET_CLASSES_SHA:
        raise ValueError("Reset classification differs from the production pin inventory")
    with reset_classes.open() as f:
        event_pins={r["end"] for r in csv.DictReader(f,delimiter="\t") if r["class"]=="gpio_event"}
    if len(event_pins)!=6:raise ValueError("Incomplete GPIO event pin inventory")
    nets={}
    with gzip.open(netfile,"rt") as f:
        for line in f:
            item=json.loads(line)
            if item["signal_type"] not in ("POWER","GROUND"):
                nets[item["dbnet_id"]]=item
    cell_up=defaultdict(list); cell_down=defaultdict(list)
    net_up=defaultdict(list); net_down=defaultdict(list)
    expected=set(a.ids)
    term_info={}
    observed_events=set()
    with gzip.open(terms,"rt") as f:
        for row in csv.DictReader(f,delimiter="\t"):
            n=int(row["dbnet_id"])
            if n not in nets:continue
            inst=row["instance"]; pin=row["pin"]; direction=row["direction"]
            master=row["master"]; src=row["mapped_driver_or_sink_source"]
            package=(inst=="<package>")
            if package:inst=f"<package>:{pin}"
            if f"{inst}/{pin}" in event_pins:observed_events.add(f"{inst}/{pin}")
            classes=tuple(sorted(set(re.findall(r"([^/|: ]+)\.(?:sv|v):[0-9]",src))))
            prev=term_info.setdefault(inst,(master,classes))
            if prev!=(master,classes):raise ValueError("Inconsistent cell source or master")
            if direction==("INPUT" if package else "OUTPUT"):
                net_up[n].append((inst,pin));cell_down[inst].append(n)
            elif direction==("OUTPUT" if package else "INPUT"):
                net_down[n].append((inst,pin));cell_up[inst].append(n)
            else:
                # Bidirectional and passive ports are physical boundaries, not
                # evidence that signal flow follows a particular direction.
                net_up[n].append((inst,pin));net_down[n].append((inst,pin))
    if observed_events!=event_pins:raise ValueError("GPIO event pins missing from D122 catalog")

    def trace(start,reverse):
        pins=net_up if reverse else net_down
        fan=cell_up if reverse else cell_down
        queue={start}; visited={start}
        boundaries={}; unresolved=Counter()
        for depth in range(4):
            onward=set()
            for net_id in sorted(queue):
                for inst,pin in pins[net_id]:
                    master,classes=term_info[inst]
                    celltype=master.partition("__")[2]
                    if classes:
                        tag="|".join(classes)
                    elif inst.startswith("<package>:"):
                        tag="package port"
                    elif not master.startswith("gf180mcu_fd_sc_"):
                        tag=master
                    elif re.match(r"(?:dff|sdf|lat|icg)",celltype):
                        tag="unresolved state/clock boundary"
                    else:
                        if depth==3:
                            unresolved["fourth unnamed gate"]+=1;continue
                        if not fan[inst]:
                            unresolved["no forward edge" if not reverse else "no backward edge"]+=1
                        onward.update(fan[inst])
                        continue
                    key=(inst,pin)
                    if key not in boundaries:boundaries[key]=(tag,depth,net_id)
            queue=onward-visited;visited.update(queue)
            if not queue:break
            if len(queue)>10000:
                unresolved["breadth limit"]+=len(queue);break
        classes=Counter(t[0] for t in boundaries.values())
        examples=[]
        for module in sorted(classes,key=lambda c:(-classes[c],c))[:8]:
            seen=sorted((v[1],inst,pin,v[2]) for (inst,pin),v in boundaries.items() if v[0]==module)
            depth,inst,pin,net_id=seen[0]
            examples.append(dict(module=module,instance=inst,pin=pin,via_net=nets[net_id]["net"],intervening_gates=depth))
        return dict(boundary_pins=dict(classes.most_common()),examples=examples,unresolved=dict(unresolved),
                    traversed_nets=len(visited))

    findings=[]
    for n in sorted(expected):
        r=nets[n]
        sinks=net_down[n]
        if len(sinks)!=r["fanout_inputs"]+r["bidirectional_terminals"]:
            raise ValueError(f"Fanout mismatch for {n}")
        direct=Counter("|".join(term_info[i][1]) or "unresolved" for i,p in sinks)
        load_pins=Counter((term_info[i][0],p) for i,p in sinks)
        events=[f"{i}/{p}" for i,p in sinks if f"{i}/{p}" in event_pins]
        if events:
            function="Supplies a functional AON GPIO asynchronous event-capture set input."
        elif sinks and all(re.search(r"__(?:dff|sdf)",term_info[i][0]) and p in ("RN","SN","SETN","RESET_B","SET_B") for i,p in sinks):
            function="Every immediate load is an asynchronous set/reset input of a mapped flip-flop."
        elif len(r["drivers"])==1:
            d=r["drivers"][0]
            function=f"Driven by {d['master']} pin {d['pin']}."
        else:
            function="No unique output pin identified."
        findings.append(dict(dbnet_id=n,net=r["net"],owner=r["owner"],owner_basis=r["owner_basis"],
                             physical_drivers=r["drivers"],input_fanout=r["fanout_inputs"],
                             bidirectional=r["bidirectional_terminals"],region_pins=r["region_pins"],
                             mapped_aliases=r["mapped_aliases"],direct_sink_modules=dict(direct.most_common()),
                             observed_function=function,async_gpio_event_inputs=events,
                             load_master_pins=[dict(master=m,pin=p,count=v) for (m,p),v in load_pins.most_common()],
                             upstream=trace(n,True),downstream=trace(n,False)))
    result=dict(catalog_sha256=digest(a.catalog/"result.json"),auditor_sha256=digest(Path(__file__)),
                reset_classes_sha256=RESET_CLASSES_SHA,
                rule="Stop at the first source-labelled cell, state/clock gate, or non-standard-cell macro in each direction; at most three unlabelled intervening gates. Count unique instance pins. This describes connectivity; it does not assign ownership of anonymous combinational cells.",
                findings=findings)
    with a.output.open("x") as f:json.dump(result,f,indent=2);f.write("\n")


if __name__=="__main__":
    main()
