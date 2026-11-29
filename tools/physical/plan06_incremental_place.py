"""Run the approved second global placement once from the D122 database."""
import argparse
import json
from pathlib import Path
import re
import time

from plan06_hpwl_replay import REVIEW_SHA
from plan06_placement_replay import BUILD, LOG_NAME, PlacementReplay, STAGE, utc
from plan06_region75_place import SEED, verified_observer, verified_step
from plan06_round2_prepare import ROOT, load, require, save, sha


def check_dispatch(log):
    # GPL-0051 is also used by routability inflation on a valid incremental run.
    require("[INFO GPL-0155] Identified 0 not placed instances" in log and "[INFO GPL-0156]" in log and
            "Source of initial instance position counters" not in log and "[InitialPlace]" not in log,
            "Unexpected initialization path")


class IncrementalPlacement(PlacementReplay):
    def get_script_path(self):
        path = Path(super().get_script_path())
        script = path.read_text()
        marker = '    puts "PLAN06_REPLAY_ARGV $args"'
        require(script.count(marker) == 1, "Unexpected D122 command wrapper")
        path.write_text(script.replace(marker, f"    lappend args {self.extra_args}\n" + marker))
        return str(path)


def reviewed_pilot():
    seed = BUILD / "d127-seed01"
    receipt = BUILD / "d127-seed-review01/result.json"
    require(sha(receipt) == "71327a9b7cc147175cf3e0f2cd3dbc3188aee9e4918c62140b7c5fafab493927",
            "D127 independent seed receipt changed")
    review = load(receipt)
    require(review["status"] == "verified" and
            all(sha(seed / name) == review[key] for name, key in
                (("state_out.json","state_sha256"), ("chip_top.odb","odb_sha256"),
                 ("chip_top.def","def_sha256"), ("nonusb.json","manifest_sha256"))),
            "Unverified D127 checkpoint")
    require(load(seed/"state_out.json") == dict(load(SEED/"state_out.json"), odb=str(seed/"chip_top.odb"),
            **{"def":str(seed/"chip_top.def")}), "D127 changed inherited inputs")
    return seed, sha(receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preflight", "execute"))
    trials = parser.add_mutually_exclusive_group()
    trials.add_argument("--d125", dest="trial", action="store_const", const="d125",
                        help="Use the approved 0.00056 initial density penalty")
    trials.add_argument("--d126", dest="trial", action="store_const", const="d126",
                        help="Use D125 with a reference HPWL of 70000000 DBU")
    trials.add_argument("--d127", dest="trial", action="store_const", const="d127",
                        help="Use the D127 reset-group checkpoint with D126 settings")
    parser.set_defaults(trial="d124")
    args = parser.parse_args()
    original = verified_step(REVIEW_SHA)
    preflight = args.mode == "preflight"
    trial = args.trial
    preflight_dir = BUILD / f"{trial}-preflight01"
    out = preflight_dir if preflight else BUILD / f"{trial}-placement01"
    seed, seed_review = reviewed_pilot() if trial == "d127" else (SEED, REVIEW_SHA)
    step = IncrementalPlacement.load(STAGE / "config.json", str(seed / "state_out.json"),
                                    pdk_root=str(ROOT / "build/t43/pdk-candidate"))
    step.argv = original.argv
    step.observe_branch = True
    step.preflight = preflight
    step.extra_args = "-incremental"
    if trial in ("d125", "d126", "d127"):
        baseline_log = BUILD / "d124-placement01/place" / LOG_NAME
        require(sha(baseline_log) == "ee5fdf06cc15357d492d70fbfa189c9899b8d9674413dadad5e16f4ce0ee2b2a" and
                re.findall(r"^PLAN06_REPLAY_ARGV (.+)$", baseline_log.read_text(), re.M)
                == [original.argv + " -incremental"], "D124 baseline mismatch")
        step.extra_args += " -init_density_penalty 0.00056"
    if trial in ("d126", "d127"):
        baseline_log = BUILD / "d125-placement01/place" / LOG_NAME
        require(sha(baseline_log) == "9f43f0da62b9df12ae94a895617a70c6fe870603c7d81e50dda5f6da30f6f74e" and
                re.findall(r"^PLAN06_REPLAY_ARGV (.+)$", baseline_log.read_text(), re.M)
                == [original.argv + " " + step.extra_args], "D125 baseline mismatch")
        step.extra_args += " -reference_hpwl 70000000"
    expected = original.argv + " " + step.extra_args
    if trial == "d127":
        baseline = BUILD / "d126-placement01/place" / LOG_NAME
        require(sha(baseline) == "6d423ac23ea0edba61ca62417828315874c21a18950533e8315b5de202229d68" and
                re.findall(r"^PLAN06_REPLAY_ARGV (.+)$", baseline.read_text(), re.M) == [expected],
                "Solver arguments differ from D126")
    runner = sha(Path(__file__))
    if not preflight:
        pre = load(preflight_dir / "result.json")
        require(pre["preflight_ok"] and pre["argv"] == expected and pre["runner_sha256"] == runner and
                pre["seed_review_sha256"] == seed_review, "Preflight mismatch")
    out.mkdir(exist_ok=False)
    start, clock = utc(), time.monotonic()
    place = out / "place"
    error = None
    try:
        step.start(step_dir=str(place))
    except Exception as exc:
        error = str(exc)
    log = (place / LOG_NAME).read_text()
    require(re.findall(r"^\+ global_placement (.+)$", log, re.M) == [original.argv] and
            re.findall(r"^PLAN06_REPLAY_ARGV (.+)$", log, re.M) == [expected], "Solver arguments differ")
    events = [json.loads(line) for line in (place / "branch.jsonl").read_text().splitlines()]
    verified_observer(events, place)
    require(events[-1]["event"] == "exit", "Incomplete native exit")
    state = place / "state_out.json"
    odb = Path(load(state)["odb"]) if state.exists() else None
    roster = re.findall(r"^\[INFO GPL-0033\] ---- Initialize Nesterov Region: (.+)$", log, re.M)
    done = re.findall(r"^\[INFO GPL-1016\] Region '(.+)' placement finished at iteration (\d+)", log, re.M)
    top = re.findall(r"^\[INFO GPL-1001\] Global placement finished at iteration (\d+)", log, re.M)
    hits = [r for r in events if r["event"] == "GPL-0323"]
    converged = (not error and events[-1]["code"] == 0 and not hits and odb is not None and odb.is_file()
                 and "[WARNING GPL-1010]" not in log and len(top) == 1
                 and sorted(roster) == sorted(["Top-level", *(name for name, _ in done)]))
    stopped = preflight and "PLAN06_PREFLIGHT_STOP" in log and not roster and not state.exists()
    save(out / "result.json", dict(mode=args.mode, preflight_ok=stopped, argv=expected, start_utc=start,
         end_utc=utc(), seconds=time.monotonic()-clock, runner_sha256=runner, seed_review_sha256=seed_review,
         native_exit=events[-1]["code"], error=error, converged=converged, named_finishes=len(done),
         top_finish=top, roster=len(roster), hits=hits, log_sha256=sha(place / LOG_NAME),
         state_sha256=sha(state) if state.exists() else None, odb_sha256=sha(odb) if odb else None))
    if preflight:
        require(stopped and error and events[-1]["code"] != 0, "Preflight did not stop before placement")
        return 0
    check_dispatch(log)
    return 0 if converged else 1


if __name__ == "__main__":
    raise SystemExit(main())
