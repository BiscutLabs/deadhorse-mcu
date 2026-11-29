"""Read the D122 OpenDB into a logical net/terminal catalog for wirelength attribution."""
import argparse
import collections
import csv
import gzip
import hashlib
import json
from pathlib import Path
import re
import time

import odb


ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build/plan06"
REVIEW_SHA = "2cfe43977b34489726d961b121f03e8bdc9e97e903d2fc2d5c88bcbd7554a408"
OLD_MANIFEST_SHA = "013f53817ec39eedccf9946ef149fa53868530b579d469857570cea78344b142"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def source_module(src):
    return sorted(set(re.findall(r"([^/|: ]+)\.(?:sv|v):[0-9]", src)))


def net_aliases(netnames):
    bits = collections.defaultdict(list)
    for name, desc in netnames.items():
        if desc.get("hide_name") or name.startswith("$"):
            continue
        vector = desc["bits"]
        for i, bit in enumerate(vector):
            if not isinstance(bit, int):
                continue
            idx = desc.get("offset", 0) + (len(vector)-1-i if desc.get("upto") else i)
            label = f"{name}[{idx}]" if len(vector)>1 or desc.get("offset", 0) else name
            bits[bit].append(label)
    return bits


def named_scope(label):
    parts = label.split(".")
    if len(parts) < 2 or re.fullmatch(r"_\d+_(?:\[\d+\])?",parts[-1]):
        return ""
    scope = ".".join(parts[:-1])
    return "" if scope in ("i_chip_core", "i_chip_core.soc") else scope


def identity(signal, drivers, aliases):
    if signal in ("POWER", "GROUND"):
        return "power distribution", "OpenDB signal type"
    if len(drivers)!=1:
        return "unresolved", "no unique output driver"
    drv=drivers[0]
    if drv["instance"]=="<package>":
        return "package input", "OpenDB boundary input"
    modules=source_module(drv["source"])
    if len(modules)==1:
        return modules[0], "mapped driver source module"
    scopes={s for a in aliases if (s:=named_scope(a))}
    if len(scopes)==1:
        return scopes.pop(), "single named mapped signal scope"
    master=drv["master"]
    if not master.startswith("gf180mcu_fd_sc_"):
        return master, "physical macro or pad driver master"
    return "unresolved", "mapped combinational driver without unique named ownership"


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output",type=Path,required=True)
    args=ap.parse_args()
    start=time.monotonic()
    out=args.output.resolve()
    out.relative_to(BUILD)
    receipt_path=BUILD/"d122-review01/result.json"
    require(sha(receipt_path)==REVIEW_SHA,"Changed D122 review receipt")
    review=load(receipt_path)
    seed=BUILD/"d122-seed01"
    state_path=seed/"state_out.json"
    require(sha(state_path)==review["state_sha256"],"Changed D122 state")
    state=load(state_path)
    dbpath=Path(state["odb"])
    mapped=Path(state["json_h"])
    require(sha(dbpath)==review["odb_sha256"] and sha(mapped)==review["inherited_views_sha256"]["json_h"],"Changed D122 views")
    old=BUILD/"round4-seed01/nonusb.json"
    require(sha(old)==OLD_MANIFEST_SHA,"Changed reset manifest")
    manifest=load(old)
    focus={}
    for g in (75,324):
        row=manifest[f"p06_reset_{g}"]
        for n in [row["leaf"],*row["actual_reset_sinks"]]:
            require(n not in focus,"Overlapping member sets")
            focus[n]=g
    top=load(mapped)["modules"]["chip_top"]
    aliases=net_aliases(top["netnames"])
    cellmap=top["cells"]
    db=odb.dbDatabase.create()
    odb.read_db(db,str(dbpath))
    block=db.getChip().getBlock()
    out.mkdir(parents=True)
    report_path=out/"nets.jsonl.gz"
    terminal_path=out/"terminals.tsv.gz"
    counts=collections.Counter()
    members=collections.defaultdict(set)
    seen_names=set()
    seen_ids=set()
    expected_names={n.getName() for n in block.getNets()}
    kinds=collections.Counter()
    with gzip.open(report_path,"wt",compresslevel=1) as jf, gzip.open(terminal_path,"wt",compresslevel=1,newline="") as tf:
        writer=csv.writer(tf,delimiter="\t",lineterminator="\n")
        writer.writerow(["dbnet_id","instance","pin","direction","master","mapped_driver_or_sink_source","odb_region","member_region"])
        # Python exposes the native ID lookup, not dbNet::getId(). Enumerate
        # allocated IDs, including holes, and compare against getNets().
        for num in range(1, max(1000000, 4*len(expected_names))):
            if len(seen_names)==len(expected_names):break
            net=odb.dbNet_getValidNet(block,num)
            if not net:continue
            name, signal=net.getName(), str(net.getSigType())
            require(num not in seen_ids and name not in seen_names,"Duplicate net identity")
            seen_ids.add(num); seen_names.add(name)
            drivers=[]
            focus_pins=collections.defaultdict(list)
            pins=collections.Counter()
            directions=collections.Counter()
            matched=set()
            for t in net.getITerms():
                inst=t.getInst()
                nm=inst.getName()
                master=inst.getMaster().getName()
                port=t.getMTerm(); pin=port.getName(); direction=str(port.getIoType())
                cell=cellmap.get(nm,{})
                if cell and cell["type"]!=master:
                    cell={}
                src=cell.get("attributes",{}).get("src","")
                region=inst.getGroup()
                g=focus.get(nm)
                if g is not None:
                    focus_pins[g].append(f"{nm}/{pin}"); members[g].add(nm)
                    require((g==75 and not region) or (g==324 and region and region.getName()=="p06_reset_324"),"Unexpected seed fence")
                writer.writerow([num,nm,pin,direction,master,src,region.getName() if region else "",g if g else ""])
                pins["iterms"]+=1; directions[direction]+=1
                if direction=="OUTPUT":
                    drivers.append(dict(instance=nm,pin=pin,master=master,source=src))
                    matches=cell.get("connections",{}).get(pin,[])
                    if len(matches)==1 and isinstance(matches[0],int):
                        matched.add(matches[0])
            for term in net.getBTerms():
                p=term.getName(); d=str(term.getIoType())
                writer.writerow([num,"<package>",p,d,"<boundary>","","",""])
                pins["bterms"]+=1
                if d=="INPUT":drivers.append(dict(instance="<package>",pin=p,master="<boundary>",source=""))
                elif d=="OUTPUT":pins["external_outputs"]+=1
                elif d=="INOUT":pins["external_inouts"]+=1
            names=sorted({a for bit in matched for a in aliases[bit]} | {name})
            owner, reason=identity(signal,drivers,names)
            kinds[reason]+=1
            record=dict(dbnet_id=num,net=name,signal_type=signal,special=net.isSpecial(),terminal_count=sum(pins[k] for k in ("iterms","bterms")),
                        iterm_count=pins["iterms"],bterm_count=pins["bterms"],fanout_inputs=directions["INPUT"]+pins["external_outputs"],
                        bidirectional_terminals=directions["INOUT"]+pins["external_inouts"],drivers=drivers,
                        mapped_driver_bits=sorted(matched),mapped_aliases=names,owner=owner,owner_basis=reason,
                        region_pins={str(k):sorted(v) for k,v in focus_pins.items()})
            jf.write(json.dumps(record,separators=(",",":"))+"\n")
            counts["iterms"]+=pins["iterms"];counts["bterms"]+=pins["bterms"];counts["nets"]+=1
            counts["supply_nets" if signal in ("POWER","GROUND") else "non_supply_nets"]+=1
            if signal not in ("POWER","GROUND"):
                for g in focus_pins:counts[f"incident_{g}"]+=1
    require(seen_names==expected_names,"Incomplete or incorrect OpenDB net IDs")
    require({n for ns in members.values() for n in ns}==set(focus),"Missing region members")
    require(counts["incident_75"]==73,"Region 75 signal coverage differs from original physical audit")
    receipt=dict(status="verified",source_odb_sha256=sha(dbpath),state_sha256=sha(state_path),mapped_sha256=sha(mapped),
                 review_sha256=REVIEW_SHA,source_sha256=sha(Path(__file__)),nets_sha256=sha(report_path),
                 terminals_sha256=sha(terminal_path),counts=counts,owner_bases=kinds,seconds=time.monotonic()-start,
                 scope="Seed topology only. Historical 75 uses the locked cell set, 324 uses its actual fence; HPWL comes from solver samples.")
    (out/"result.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(dict(counts))


if __name__=="__main__":
    main()
