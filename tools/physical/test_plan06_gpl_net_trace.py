"""Cross-check the native sampler against an archived reduced placement and OpenDB."""
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import time

import odb

from plan06_gpl_trace import BUILD, digest


FIELDS = ["dbnet_id", "net", "degree", "lx", "ly", "ux", "uy", "hpwl_dbu"]
HERE = Path(__file__).resolve().parent


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def validate(rows, block, native):
    ids = set()
    total = 0
    for row in rows:
        num = int(row["dbnet_id"])
        net = odb.dbNet_getValidNet(block, num)
        require(net is not None and net.getName() == row["net"] and num not in ids,
                "wrong OpenDB identity")
        ids.add(num)
        require(int(row["degree"]) == len(net.getITerms()) + len(net.getBTerms()), "wrong net degree")
        lx, ly, ux, uy = [int(row[k]) for k in ("lx", "ly", "ux", "uy")]
        hpwl = int(row["hpwl_dbu"])
        require(hpwl == (0 if ux < lx else (ux-lx)+(uy-ly)), "wrong net half-perimeter")
        total += hpwl
    require(total == native, "wrong chip total")
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(BUILD)
    out.mkdir(exist_ok=False)
    original = BUILD / "branch-observer01"
    tcl = out / "fixture.tcl"
    baseline_script = (original/"smoke.tcl").read_text()
    baseline_odb = original/"smoke.odb"
    candidate_odb = out/"fixture.odb"
    require(baseline_script.count(str(baseline_odb)) == 1, "fixture write location changed")
    tcl.write_text(baseline_script.replace(str(baseline_odb), str(candidate_odb)))
    start = time.monotonic()
    started = datetime.now(timezone.utc).isoformat()
    launcher = HERE/"plan06_gpl_net_trace.py"
    samples = out/"nets"
    command = ["python3", str(launcher), "--output", str(out/"branch.jsonl"), "--samples",
               str(samples), "--iterations", "498,593", "--", "-no_init", "-exit", "-threads", "1", str(tcl)]
    with (out/"run.log").open("x") as f:
        subprocess.run(command, check=True, stdout=f, stderr=subprocess.STDOUT)
    require(digest(candidate_odb) == digest(baseline_odb), "reduced placed database changed")
    db = odb.dbDatabase.create()
    odb.read_db(db, str(baseline_odb))
    block = db.getChip().getBlock()
    log = (original/"verified-clip.log").read_text().splitlines()
    # The small fixture has three active regions and no convergence before the
    # first recorded completion at 731. Each emits the same NewHPWL every update.
    early = log[:next(i for i,line in enumerate(log) if "placement finished at iteration" in line)]
    native = [int(line.rsplit(" ",1)[1]) for line in early if "[DEBUG GPL-updateNextIter] NewHPWL:" in line]
    expected = {498:46991631, 593:47529048}
    checks = {}
    faults = {}
    for iteration, reference in expected.items():
        native_values = native[3*iteration:3*iteration+3]
        require(native_values == [reference]*3, "prior native totals differ")
        snap = json.loads((samples/f"iter-{iteration}.json").read_bytes())
        with (samples/f"iter-{iteration}.tsv").open() as f:
            reader = csv.DictReader(f, delimiter="\t")
            require(reader.fieldnames == FIELDS, "unexpected TSV schema")
            rows = list(reader)
        require(snap["native_dbu"] == reference and len(rows) == snap["nets"] == 239, "wrong sample scope")
        validate(rows, block, reference)
        checks[iteration] = snap
        if iteration == 498:
            for label, prop, wrong, total in (("swapped_name","net",rows[1]["net"],reference),
                                             ("wrong_bound","ux",str(int(rows[0]["ux"])+1),reference),
                                             ("off_by_one_total",None,None,reference+1)):
                changed = [dict(row) for row in rows]
                if prop:
                    changed[0][prop] = wrong
                try:
                    validate(changed, block, total)
                except ValueError as exc:
                    faults[label] = str(exc)
                else:
                    raise ValueError("negative control escaped: " + label)
    paths = [launcher, HERE/"plan06_gpl_net_trace_gdb.py", HERE/"plan06_gpl_trace_gdb.py",
             HERE/"plan06_gpl_trace.py",HERE/"plan06_gpl_trace_types.lock.json",Path(__file__).resolve()]
    root = HERE.parents[1]
    result = dict(status="verified_native_net_sampler", source_sha256={str(p.relative_to(root)):digest(p) for p in paths},
                  fields=FIELDS, checks=checks, negative_controls=faults, odb_unchanged_sha256=digest(candidate_odb),
                  fixture_sha256={str(p):digest(p) for p in (original/"smoke.tcl",original/"verified-clip.log",tcl,out/"run.log",out/"branch.jsonl")},
                  started_utc=started, ended_utc=datetime.now(timezone.utc).isoformat(),
                  seconds=time.monotonic()-start, command=command)
    (out/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(result["status"], result["checks"], result["negative_controls"])


if __name__ == "__main__":
    main()
