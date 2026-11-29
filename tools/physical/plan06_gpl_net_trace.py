"""Observe two native placement wirelength snapshots without changing the solver."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from plan06_gpl_trace import BUILD, ELF_HASH, GDB, OPENROAD, digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--samples", required=True, type=Path)
    parser.add_argument("--iterations", required=True)
    parser.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    iterations = [int(i) for i in args.iterations.split(",")]
    if not iterations or min(iterations) < 0 or len(set(iterations)) != len(iterations):
        parser.error("Iterations must be distinct nonnegative integers")
    if args.args[:1] != ["--"] or len(args.args) < 2:
        parser.error("Supply the original OpenROAD arguments after --")
    branch, samples = args.output.resolve(), args.samples.resolve()
    for path in (branch, samples):
        path.relative_to(BUILD)
    types = BUILD / "probe-types-cache01/types.o"
    types_lock = Path(__file__).with_name("plan06_gpl_trace_types.lock.json")
    elf = OPENROAD / ".openroad-wrapped"
    if digest(elf) != ELF_HASH or digest(types) != json.loads(types_lock.read_bytes())["types_sha256"]:
        raise ValueError("Unexpected OpenROAD ELF or source-derived types")
    observer = Path(__file__).with_name("plan06_gpl_net_trace_gdb.py")
    branch_observer = Path(__file__).with_name("plan06_gpl_trace_gdb.py")
    samples.mkdir(exist_ok=False)
    with branch.open("x") as f:
        print(json.dumps(dict(event="observer", openroad_sha256=ELF_HASH, types_sha256=digest(types),
                              script_sha256=digest(branch_observer), net_observer_sha256=digest(observer),
                              argv=args.args[1:], gdb=str(GDB))), file=f)
    env = dict(os.environ, PLAN06_TRACE_FILE=str(branch), PLAN06_TYPES_FILE=str(types),
               PLAN06_EXPECT_ELF=str(elf), PLAN06_TRACE_COMPLETION="0",
               PLAN06_NET_SAMPLES=str(samples), PLAN06_NET_ITERATIONS=json.dumps(iterations))
    code = subprocess.run([str(GDB), "--nx", "--batch-silent", "-x", str(observer), "-x",
                           str(branch_observer), "--args", str(OPENROAD / "openroad"),
                           *args.args[1:]], env=env).returncode
    events = [json.loads(line) for line in branch.read_text().splitlines()]
    if events[-1] != {"event": "exit", "code": code}:
        raise RuntimeError("Incomplete native run; see " + str(branch))
    if not (samples / "armed.json").is_file():
        raise RuntimeError("Net observer failed to arm")
    for iteration in iterations:
        snap = json.loads((samples / f"iter-{iteration}.json").read_bytes())
        if snap["sum_dbu"] != snap["native_dbu"] or snap["sha256"] != digest(samples / f"iter-{iteration}.tsv"):
            raise ValueError("Unverified snapshot at iteration " + str(iteration))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
