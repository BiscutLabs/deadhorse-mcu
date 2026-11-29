"""Sample the unchanged D122 placement at the minimum and divergence iterations."""
import argparse
import json
from pathlib import Path
from itertools import zip_longest
import sys
import time

from plan06_placement_replay import BUILD, LOG_NAME, PlacementReplay, STAGE, utc
from plan06_region75_place import SEED, verified_step
from plan06_hpwl_attribution import snapshot, TOTALS
from plan06_round2_prepare import ROOT, load, require, save, sha

REFERENCE = BUILD / "d122-place01"
LOG_SHA = "ece1b1f65525894a29f0ca3c6cb349adc8556b0656057b4f33f279ecc18ff7f4"
BRANCH_SHA = "ead6b3347c2e1ee9535fa8c6f3de5f2bf51c5842ce6b880c8c6985dc5f979a2e"
REVIEW_SHA = "2cfe43977b34489726d961b121f03e8bdc9e97e903d2fc2d5c88bcbd7554a408"


class DiagnosticPlacement(PlacementReplay):
    def get_command(self):
        self.observe_branch = False
        args = super().get_command()
        directory = Path(self.step_dir)
        launcher = Path(__file__).with_name("plan06_gpl_net_trace.py")
        return [sys.executable, str(launcher), "--output", str(directory / "branch.jsonl"),
                "--samples", str(directory / "samples"), "--iterations", "498,593", "--", *args[1:]]


def validate(place):
    reference = REFERENCE / "place"
    require(sha(reference / LOG_NAME) == LOG_SHA and sha(reference / "branch.jsonl") == BRANCH_SHA,
            "D122 reference changed")
    # Run-directory paths in wrapper metadata may vary. All native solver rows must agree.
    def solver_rows(directory):
        with (directory / LOG_NAME).open() as stream:
            for line in stream:
                if line.startswith(("[INFO GPL-", "[DEBUG GPL-", "[WARNING GPL-", "[ERROR GPL-",
                                    "PLAN06_REPLAY_ARGV ", "+ global_placement ")) or "|" in line:
                    yield line

    count = 0
    for before, after in zip_longest(solver_rows(reference), solver_rows(place)):
        require(before == after, f"D122 solver trajectory differs at row {count + 1}: {before!r} / {after!r}")
        count += 1
    require(count > 1000, "Missing solver debug rows")
    def branch(directory):
        return [json.loads(row) for row in (directory / "branch.jsonl").read_text().splitlines()]
    events = branch(place)
    original = branch(reference)
    require(not (place / "samples/error.json").exists(), "Observation failed")
    require([row for row in events if row["event"] in ("GPL-0323", "exit")] == original[2:] and
            not (place / "state_out.json").exists(), "Native divergence observation differs")
    for iteration in TOTALS:
        snapshot(place / "samples", iteration)
    return count


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--qualification", type=Path, required=True)
    ap.add_argument("--qualification-sha256", required=True)
    opts = ap.parse_args()
    out = opts.output.resolve()
    out.relative_to(BUILD)
    original = verified_step(REVIEW_SHA)
    require(sha(REFERENCE / "place" / LOG_NAME) == LOG_SHA, "Reference log changed")
    require(sha(opts.qualification) == opts.qualification_sha256, "Changed fixture qualification")
    pre = load(opts.qualification)
    require(pre["status"] == "verified_native_net_sampler" and
            set(pre["negative_controls"]) == {"swapped_name", "wrong_bound", "off_by_one_total"} and
            all(sha(ROOT / name) == digest for name, digest in pre["source_sha256"].items()) and
            all(sha(opts.qualification.parent / "nets" / f"iter-{i}.tsv") == pre["checks"][str(i)]["sha256"]
                for i in TOTALS), "Observer differs from qualified fixture")
    step = DiagnosticPlacement.load(STAGE / "config.json", str(SEED / "state_out.json"),
                                    pdk_root=str(ROOT / "build/t43/pdk-candidate"))
    step.argv = original.argv
    step.preflight = False
    out.mkdir(parents=True, exist_ok=False)
    start, clock = utc(), time.monotonic()
    with (BUILD / "d123-placement-started.json").open("x") as marker:
        json.dump(dict(start_utc=start, output=str(out), review_sha256=REVIEW_SHA,
                       runner_sha256=sha(Path(__file__)), qualification_sha256=opts.qualification_sha256), marker)
    place = out / "place"
    try:
        step.start(step_dir=str(place))
    except Exception as exc:
        require("GPL-0307" in str(exc), f"Unexpected placement termination: {exc}")
    rows = validate(place)
    snapshots = {i: sha(place / "samples" / f"iter-{i}.tsv") for i in TOTALS}
    save(out / "result.json", dict(start_utc=start, end_utc=utc(), seconds=time.monotonic()-clock,
                                   snapshots_sha256=snapshots,
                                   qualification_sha256=opts.qualification_sha256,
                                   solver_rows=rows, log_sha256=sha(place / LOG_NAME),
                                   branch_sha256=sha(place / "branch.jsonl"), seed_review_sha256=REVIEW_SHA))


if __name__ == "__main__":
    main()
