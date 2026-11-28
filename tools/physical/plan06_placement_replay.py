"""Replay only the archived GPL-0307 step, with diagnostic logging and unchanged placement arguments."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import time

from librelane.steps import openroad
from plan06_phi import GPL
from plan06_round2_prepare import ROOT, load, require, save, sha


BUILD = ROOT / "build/plan06"
STAGE = BUILD / "third-input01/runs/place/01-openroad-globalplacement"
HISTORY = STAGE / "openroad-globalplacement.log"
LABEL = "PLAN06_REPLAY_ARGV"
LOG_NAME = "openroad-globalplacement.log"


def utc():
    return datetime.now(timezone.utc).isoformat()


def authenticated_inputs():
    review_path = BUILD / "third-review01/result.json"
    require(sha(review_path) == "930fc7385cdea68898b7fb30063e94cdf34ce13ca2db5ac19fcf8b08f1f40c5d",
            "Third placement review changed")
    expected = {
        "config.json": "3c5c82dfd3a6f0561228f02fe30193b3d8f6ad081d4417ff588e628afc98c6d3",
        LOG_NAME: "26d379926efce9b02aff8b2baa8bc768a27038d98298b7ca2c34dbd1eb40d1e3",
        "state_in.json": load(review_path)["state_sha256"],
    }
    require(all(sha(STAGE/name) == digest for name,digest in expected.items()), "Archived placement input changed")
    state = load(STAGE/"state_in.json")
    require({k:sha(Path(path)) for k,path in state.items() if k != "metrics"} == load(review_path)["views_sha256"],
            "Checkpoint view mismatch")
    config = load(STAGE/"config.json")
    prepared_path = BUILD/"round2-input03/prepared.json"
    require(sha(prepared_path)==load(review_path)["prepare_sha256"],"Prepared artifact manifest changed")
    prepared = load(prepared_path)
    sdc = Path(config["PNR_SDC_FILE"])
    require(sha(sdc) == prepared["artifacts"][str(sdc.relative_to(BUILD/"round2-input03"))], "Changed placement SDC")
    prior = HISTORY.read_text()
    argv, = re.findall(r"^\+ global_placement (.+)$", prior, re.M)
    return argv


class PlacementReplay(openroad.GlobalPlacement):
    def get_script_path(self):
        upstream = Path(super().get_script_path())
        require(sha(upstream) == GPL, "Unreviewed native placer script")
        script = Path(self.step_dir)/"observe.tcl"
        # The Tcl wrapper observes the exact solver invocation. It forwards the
        # argument list verbatim, or stops at that boundary in preflight mode.
        end = 'error "PLAN06_PREFLIGHT_STOP"' if self.preflight else "return [uplevel 1 [list plan06_place {*}$args]]"
        script.write_text(f"""set_debug_level GPL np 1
set_debug_level GPL updateNextIter 1
rename global_placement plan06_place
proc global_placement {{args}} {{
    if {{$args ne {{{self.argv}}}}} {{error "Unexpected placer arguments: $args"}}
    puts "{LABEL} $args"
    {end}
}}
source {{{upstream}}}
""")
        return str(script)

    def get_command(self):
        command = super().get_command()
        require(command[:5] == ["openroad","-exit","-threads","32","-no_splash"],
                "Placement binary flags differ from the archived command")
        if self.observe_branch:
            command = [sys.executable,str(Path(__file__).with_name("plan06_gpl_trace.py")),
                       "--output",str(Path(self.step_dir)/"branch.jsonl"),"--",*command[1:]]
        return command


def trajectory(log):
    # Compare all periodic rows, every named convergence and the actual warnings.
    return [line for line in log.splitlines() if re.match(r"^\s*\d+\s*\|",line)
            or re.match(r"^\[(?:INFO GPL-1016|WARNING GPL-032[34]|ERROR GPL-0307)\]",line)]


def attribute(out):
    from plan06_gpl_decode import decode, f32
    from plan06_gpl_trace import ELF_HASH, GDB
    argv = authenticated_inputs()
    run = load(out/"result.json")
    log = out/"place"/LOG_NAME
    require(run["mode"]=="execute" and run["same_setup"] and run["trajectory_equal"] and
            run["solver_argv"] == argv and run["gpl_0307"] and sha(log)==run["log_sha256"],
            "Replay does not match the archived run")
    raw = log.read_text()
    prior = HISTORY.read_text()
    rows = trajectory(raw)
    require(re.findall(r"^PLAN06_REPLAY_ARGV (.+)$", raw, re.M) == [argv] and
            re.findall(r"^\+ global_placement (.+)$", raw, re.M) == [argv] and
            raw.partition("+ global_placement ")[0] == prior.partition("+ global_placement ")[0] and
            rows == trajectory(prior) and len(rows) == run["replay_rows"] == run["archived_rows"],
            "Raw placement setup or trajectory differs from archive")
    warning_count = raw.count("[WARNING GPL-0323]")
    del raw
    branch = out/"place/branch.jsonl"
    events = [json.loads(line) for line in branch.read_text().splitlines()]
    hits = [r for r in events if r["event"]=="GPL-0323"]
    require([r["event"] for r in events] == ["observer","armed",*(["GPL-0323"]*len(hits)),"exit"] and
            events[-1]["code"]==1 and 0<len(hits)==warning_count==run["gpl_0323"],"Incomplete direct observation")
    controls = BUILD/"branch-observer01/result.json"
    require(sha(controls) == "6645a31de21e543cfc0788065fdd0af4f77a2cf9de75712b27e126de8602b5a8",
            "Observer qualification receipt changed")
    qualified = load(controls)
    # The qualified files came from the Windows worktree. Git stores these four
    # text files with LF, while the immutable receipt and event header record
    # the original bytes. Preserve both identities across a fresh checkout.
    git_sources = {
        "plan06_gpl_trace.py": "27dbe2c40cbbcd967c7e8032984552cf3a361e2427bc985500fcd6655b65b239",
        "plan06_gpl_trace_gdb.py": "c91a9e287da6b42e6fdb2612b6aa2313642a8531a163b3d347dde2cf238874ee",
        "plan06_gpl_trace_types.py": "45a3c5dd24fa38bbf4e794e035719d48fdd1af5192eb0800581e0c32fc377f05",
        "plan06_gpl_trace_types.lock.json": "9a95f8bdae62fb9fd34373797bfd06de808f59748d04edc485d7d95ca4505ca3",
    }
    require(git_sources.keys() == qualified["files"].keys(), "Observer file list differs from qualification")
    for name, digest in git_sources.items():
        data = Path(__file__).with_name(name).read_bytes().replace(b"\r\n", b"\n")
        require(hashlib.sha256(data).hexdigest() == digest, f"Observer source differs from qualification: {name}")
    expected_args = ["-exit","-threads","32","-no_splash","-metrics",str(out/"place/or_metrics_out.json"),
                     str(out/"place/observe.tcl")]
    require(events[0] == dict(event="observer", openroad_sha256=ELF_HASH, types_sha256=qualified["types_sha256"],
                               script_sha256=qualified["files"]["plan06_gpl_trace_gdb.py"], gdb=str(GDB),
                               argv=expected_args) and
            events[1] == dict(event="armed", source="NesterovBase::checkDivergence", offset="0x6a",
                              sampled_at="isDiverged_ = true", units="DBU"), "Unqualified observer or branch")
    with log.open() as stream:
        decoded = decode(stream)
    warn = decoded["warning"]
    require(decoded["status"]=="identified" and sorted(warn["definite"])==sorted(r["region"] for r in hits) and
            all(r["iteration"]==warn["iteration"] for r in hits),"Independent log attribution disagrees")
    units, = map(int,re.findall(r"^\[INFO GPL-0002\] DBU: (\d+)$",prior,re.M))
    # Follow the archived checkpoint review back to the exact reset-group map.
    third_review = load(BUILD/"third-review01/result.json")
    stopped = BUILD/"round4-stopped-seed01/result.json"
    seed = BUILD/"round4-seed01/seed.json"
    manifest_path = BUILD/"round4-seed01/nonusb.json"
    require(sha(stopped) == third_review["stopped_seed_review"] and
            load(stopped)["source_odb_sha256"] == third_review["views_sha256"]["odb"] and
            sha(seed) == load(stopped)["seed_sha256"] and
            sha(manifest_path) == load(seed)["manifest_sha256"], "Reset-group manifest mismatch")
    manifest = load(manifest_path)
    findings = []
    for hit in hits:
        now, low = hit["overflow"], hit["min_overflow"]
        wire, wire_min = hit["hpwl_dbu"], hit["hpwl_at_min_overflow_dbu"]
        require(now<f32(0.2) and f32(now-low)>=f32(0.02) and f32(wire)>f32(f32(1.2)*wire_min),
                "Observed fields do not satisfy GPL-0323")
        row = manifest.get(hit["region"])
        require(row is not None or not hit["region"].startswith("p06_reset_"), "Unknown reset placement region")
        findings.append(dict(**hit,leaf=row["leaf"] if row else None,
                             sinks=len(row["actual_reset_sinks"]) if row else None,
                             hpwl_um=wire/units,hpwl_at_min_overflow_um=wire_min/units,
                             overflow_rise=now-low,hpwl_growth_pct=100*(wire/wire_min-1)))
    save(out/"attribution.json",dict(findings=findings,debug_log=decoded,branch_sha256=sha(branch),
                                    replay_log_sha256=sha(log),database_units_per_um=units))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=("preflight","execute","analyze"))
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--observe-branch",action="store_true",help="Use the qualified debugger on the pinned native solver")
    a = ap.parse_args()
    require(a.mode != "execute" or a.observe_branch,"Production replay requires direct branch observation")
    out = a.output.resolve()
    out.relative_to(BUILD)
    if a.mode == "analyze":
        attribute(out)
        return
    stage = STAGE
    argv = authenticated_inputs()
    step = PlacementReplay.load(stage/"config.json", str(stage/"state_in.json"), pdk_root=str(ROOT/"build/t43/pdk-candidate"))
    step.argv = argv
    step.preflight = a.mode == "preflight"
    step.observe_branch = a.observe_branch
    out.mkdir(parents=True, exist_ok=False)
    if not step.preflight:
        with (BUILD/"d120-placement-replay-started.json").open("x") as token:
            json.dump(dict(start_utc=utc(),stage=str(stage),output=str(out),source=sha(Path(__file__)),
                           observer_sha256=sha(Path(__file__).with_name("plan06_gpl_trace.py"))
                           if step.observe_branch else None),token)
    start = time.monotonic()
    began = utc()
    error = None
    try:
        step.start(step_dir=str(out/"place"))
    except Exception as exc:
        error = str(exc)
    logfile = out/"place"/LOG_NAME
    raw = logfile.read_text()
    prior = HISTORY.read_text()
    same_setup = raw.split("+ global_placement ",1)[0] == prior.split("+ global_placement ",1)[0]
    current_rows, old_rows = trajectory(raw), trajectory(prior)
    save(out/"result.json", dict(mode=a.mode,start_utc=began,end_utc=utc(),seconds=time.monotonic()-start,
         solver_argv=argv if LABEL+" "+argv in raw else None,step_error=error,
         gpl_0307="[ERROR GPL-0307]" in raw,gpl_0323=raw.count("[WARNING GPL-0323]"),
         same_setup=same_setup,trajectory_equal=current_rows==old_rows,
         replay_rows=len(current_rows),archived_rows=len(old_rows),log_sha256=sha(logfile)))
    require(LABEL+" "+argv in raw and same_setup, "Did not reproduce original placement setup")
    if step.preflight:
        require(error and "PLAN06_PREFLIGHT_STOP" in raw and not current_rows, "Preflight crossed solver boundary")
    else:
        require(error and "[ERROR GPL-0307]" in raw and current_rows == old_rows,
                "Diagnostic trajectory differs from the archived failure")


if __name__ == "__main__":
    main()
