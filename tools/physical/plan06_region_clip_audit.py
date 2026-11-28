"""Check the reduced region's actual input/output ODBs and compare the recorded placement samples."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan06_region_clip import BUILD, ENV, GROUP, STATE, intersection
from plan06_round2_prepare import load, require, save, sha
from plan06_round2_regions import box, center, db_at


def check_group(block, members, bounds):
    group=block.findGroup(GROUP)
    require(group and {i.getName() for i in group.getInsts()} == members, "Incorrect target members")
    region=group.getRegion()
    require(region.getRegionType()=="EXCLUSIVE" and [box(b) for b in region.getBoundaries()]==[bounds],
            "Incorrect target fence")
    for inst in group.getInsts():
        shape=box(inst.getBBox())
        require(intersection(bounds,shape)==shape, "Target escaped fence")


def samples(log):
    result={}
    for line in log.splitlines():
        m=re.fullmatch(r"\s*(470|580)\s*\|\s*([0-9.]+)\s*\|\s*(\S+)\s*\|.*\("+GROUP+r"\)",line)
        if m:
            require(m[1] not in result,"Repeated sample or optimizer restart")
            result[m[1]]=dict(overflow=float(m[2]),hpwl_um=float(m[3]))
    require(set(result)=={"470","580"}, "Incomplete placement comparison")
    return result


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case",type=Path,required=True)
    ap.add_argument("--output",type=Path,required=True)
    args=ap.parse_args()
    case,out=args.case.resolve(),args.output.resolve()
    for path in (case,out):
        path.relative_to(BUILD)
    out.mkdir(parents=True,exist_ok=False)
    source=Path(load(STATE)["odb"])
    info=load(case/"extraction.json")
    require(sha(source)==info["parent"] and sha(case/"clip.def")==info["clip_sha256"], "Unexpected fixture input")
    source_db,parent=db_at(source)
    bindings=load(case/"bindings.json")
    aliases,nets=bindings["instances"],bindings["nets"]
    manifest=load(BUILD/"round4-seed01/nonusb.json")[GROUP]
    originals={manifest["leaf"],*manifest["actual_reset_sinks"]}
    members={aliases[n] for n in originals}
    bounds=tuple(manifest["bounds"])
    # Read the generated DEF through OpenROAD, independently of the extractor.
    script=out/"read.tcl"
    odbfile=out/"input.odb"
    script.write_text(f"""source {{{ENV}}}
read_lef $::env(TECH_LEF)
foreach lef $::env(CELL_LEFS) {{read_lef $lef}}
read_def {{{case/'clip.def'}}}
write_db {{{odbfile}}}
""")
    with (out/"read.log").open("x") as log:
        subprocess.run(["openroad","-no_init","-exit",str(script)],stdout=log,stderr=subprocess.STDOUT,check=True)
    input_db,initial=db_at(odbfile)
    check_group(initial,members,bounds)
    raw=(case/"placement.log").read_text()
    result=load(case/"run.json")
    require("GPL-0307" not in raw and "GPL-0323" not in raw, "Reinspect observed chip divergence signature")
    placed_path=case/"placed.odb"
    require((result["returncode"]==0)==placed_path.exists(),"Ambiguous placement result")
    target_nets=set()
    for name,alias in aliases.items():
        original=parent.findInst(name)
        copy=initial.findInst(alias)
        require(copy and (original.getMaster().getName(),original.getOrient(),box(original.getBBox()),original.isFixed()) ==
                (copy.getMaster().getName(),copy.getOrient(),box(copy.getBBox()),copy.isFixed()), "Geometry differs: "+name)
        for pin in original.getITerms():
            net=pin.getNet()
            if not net or net.getSigType() in ("POWER","GROUND"):
                continue
            local=copy.findITerm(pin.getMTerm().getName()).getNet()
            require(local and nets[local.getName()]==net.getName(), "Incorrect retained pin connectivity: "+name)
            if name in originals:
                target_nets.add(net.getName())
    locations=set()
    for pin in initial.getBTerms():
        shape,=pin.getBPins()[0].getBoxes()
        site=shape.getTechLayer().getName(),box(shape)
        require(site not in locations,"Colliding projected terminals")
        locations.add(site)
    worst_distance=None
    if placed_path.exists():
        output_db,placed=db_at(placed_path)
        check_group(placed,members,bounds)
        x,y=center(placed.findInst(aliases[manifest["leaf"]]))
        distances=[]
        for name in manifest["actual_reset_sinks"]:
            X,Y=center(placed.findInst(aliases[name]))
            distances.append(abs(x-X)+abs(y-Y))
        worst_distance=max(distances)
        require(worst_distance<=manifest["max_distance_dbu"],"Reduced placement exceeds original distance bound")
    else:
        require("[ERROR GPL-0305]" in raw,"Unrecognized failure in reduced experiment")
    # Exercise the same membership check on a damaged in-memory copy.
    group=initial.findGroup(GROUP)
    group.removeInst(initial.findInst(aliases[manifest["leaf"]]))
    try:
        check_group(initial,members,bounds)
    except ValueError as e:
        require(str(e)=="Incorrect target members","Wrong reason for fault rejection")
    else:
        raise ValueError("Wrong-member control escaped")
    chiplog=ENV.parent/"openroad-globalplacement.log"
    complete=re.findall("Region '"+GROUP+"' placement finished at iteration (\\d+)",raw)
    require(len(complete)==1,"No confirmed target-region completion")
    save(out/"result.json",dict(status="verified_target_region_completion",source_odb_sha256=sha(source),
         placed_odb_sha256=sha(placed_path) if placed_path.exists() else None,
         checked_instances=len(aliases),target_nets=len(target_nets),placement_returncode=result["returncode"],
         unique_terminals=len(locations),target_iteration=int(complete[0]),max_distance_dbu=worst_distance,
         distance_limit_dbu=manifest["max_distance_dbu"],dbu_per_um=initial.getDbUnitsPerMicron(),
         wrong_member="rejected",reduced_samples=samples(raw),chip_samples=samples(chiplog.read_text())))


if __name__=="__main__":
    main()
