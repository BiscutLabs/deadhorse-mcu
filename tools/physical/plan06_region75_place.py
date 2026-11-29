"""Run only the D122 global-placement step from the independently audited D119 derivative."""
import argparse
import json
from pathlib import Path
import re
import time

from plan06_placement_replay import BUILD, LOG_NAME, PlacementReplay, STAGE, authenticated_inputs, trajectory, utc
from plan06_round2_prepare import ROOT, load, require, save, sha
from plan06_gpl_trace import ELF_HASH, OPENROAD

SEED = BUILD / "d122-seed01"
REVIEW = BUILD / "d122-review01/result.json"
SITES = BUILD / "region75-legal03/result.json"
SITES_SHA256 = "2d30bec0eacc6c7c826640f02f59a0b432c05b924ad26c6242a833e188237aac"
PREFLIGHT = BUILD / "d122-preflight01"


def verified_observer(events, place):
    qualified = BUILD / "d120-replay01/place/branch.jsonl"
    require(sha(qualified) == "9ec350a6d30cbf59dfac87699b3e141bffe044fe620660fa1a127e2727fb0713",
            "D120 branch qualification changed")
    header, armed = [json.loads(line) for line in qualified.read_text().splitlines()[:2]]
    expected_args = ["-exit","-threads","32","-no_splash","-metrics",str(place/"or_metrics_out.json"),
                     str(place/"observe.tcl")]
    require(events[:2] == [dict(header, argv=expected_args), armed], "Unqualified native observer or command")


def verified_step(review_sha):
    argv = authenticated_inputs()
    require(sha(REVIEW) == review_sha, "Independent receipt changed")
    review = load(REVIEW)
    require(review["status"] == "verified" and sha(SITES) == review["candidate_sha256"] == SITES_SHA256,
            "Wrong reviewed region 75 sites")
    for name, key in [("state_out.json", "state_sha256"), ("chip_top.odb", "odb_sha256"),
                      ("chip_top.def", "def_sha256"), ("nonusb.json", "manifest_sha256")]:
        require(sha(SEED / name) == review[key], "Seed changed: " + name)
    state = load(SEED / "state_out.json")
    original = load(STAGE / "state_in.json")
    require(state == dict(original, odb=str(SEED / "chip_top.odb"), **{"def": str(SEED / "chip_top.def")}),
            "Changed inherited checkpoint views or metrics")
    require(sha(OPENROAD / ".openroad-wrapped") == ELF_HASH, "Unqualified OpenROAD build")
    step = PlacementReplay.load(STAGE / "config.json", str(SEED / "state_out.json"),
                                pdk_root=str(ROOT / "build/t43/pdk-candidate"))
    step.argv = argv
    step.observe_branch = True
    return step


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=("preflight", "execute"))
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--review-sha256", required=True)
    args = ap.parse_args()
    step = verified_step(args.review_sha256)
    step.preflight = args.mode == "preflight"
    output = args.output.resolve()
    output.relative_to(BUILD)
    source_sha = sha(Path(__file__))
    if not step.preflight:
        pre = load(PREFLIGHT / "result.json")
        require(pre["mode"] == "preflight" and pre["preflight_confirmed"] and
                pre["runner_sha256"] == source_sha and pre["reviewed_seed_sha256"] == args.review_sha256 and
                pre["argv"] == step.argv and sha(PREFLIGHT/"place"/LOG_NAME) == pre["log_sha256"] and
                sha(PREFLIGHT/"place/branch.jsonl") == pre["branch_sha256"],
                "Missing matching preflight for this reviewed placement")
    output.mkdir(parents=True, exist_ok=False)
    began, start = utc(), time.monotonic()
    if not step.preflight:
        with (BUILD / "d122-placement-started.json").open("x") as f:
            json.dump(dict(start_utc=began, output=str(output), approved_sites=SITES_SHA256,
                           review_sha256=args.review_sha256, runner_sha256=source_sha), f)
    place = output / "place"
    failure = None
    try:
        step.start(step_dir=str(place))
    except Exception as exc:
        failure = str(exc)
    logfile = place / LOG_NAME
    log = logfile.read_text()
    check_argv = re.findall(r"^PLAN06_REPLAY_ARGV (.+)$", log, re.M) == [step.argv]
    require(check_argv and re.findall(r"^\+ global_placement (.+)$", log, re.M) == [step.argv],
            "Mismatch in native placement command")
    branch_file = place / "branch.jsonl"
    events = [json.loads(line) for line in branch_file.read_text().splitlines()]
    verified_observer(events, place)
    hits = [r for r in events if r["event"] == "GPL-0323"]
    require([r["event"] for r in events] == ["observer","armed",*(["GPL-0323"]*len(hits)),"exit"]
            and len(hits) == log.count("[WARNING GPL-0323]"), "Incomplete divergence observation")
    output_state = place / "state_out.json"
    native_code = events[-1]["code"]
    if step.preflight:
        require(failure and native_code != 0 and "PLAN06_PREFLIGHT_STOP" in log and
                not trajectory(log) and "[INFO GPL-0033]" not in log and not output_state.exists(),
                "Preflight did not stop at the solver boundary")
    receipt = dict(mode=args.mode, start_utc=began, end_utc=utc(), seconds=time.monotonic()-start,
                   runner_sha256=source_sha, preflight_confirmed=step.preflight,
                   argv=step.argv, reviewed_seed_sha256=args.review_sha256, error=failure,
                   native_exit=native_code, warnings=hits, log_sha256=sha(logfile),
                   branch_sha256=sha(branch_file), state_out_sha256=sha(output_state) if output_state.exists() else None)
    save(output / "result.json", receipt)
    if step.preflight:
        return 0
    if failure:
        print(failure)
        return 1
    require(native_code==0 and not hits and output_state.exists() and Path(load(output_state)["odb"]).is_file(),
            "Placement did not return a usable ODB")
    print("Global placement completed. Audit the output checkpoint.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
