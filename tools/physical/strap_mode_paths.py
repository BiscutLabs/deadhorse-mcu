"""Exercise mode-specific straps on a checked T45 placement; never run the flow."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).with_suffix(".tcl")


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def validate(target, modes):
    with (target / "identities.tsv").open() as f:
        roles = {r["endpoint"]: r["origin"] for r in csv.DictReader(f, delimiter="\t")}
    if Counter(roles.values()) != {"boot": 1, "sync": 4, "event": 1}:
        raise ValueError("Incorrect placed sample, synchronizer or event set")
    observed = {case: {} for case in [*modes, "base", "whole-pad-fault"]}
    with (target / "paths.tsv").open() as f:
        for r in csv.DictReader(f, delimiter="\t"):
            key = (r["launch_clock"], r["polarity"], r["end"], r["role"])
            if r["start"] != "bidir_PAD[2]" or key in observed[r["case"]]:
                raise ValueError("Unexpected launch or duplicate path")
            observed[r["case"]][key] = r["slack"]
    base = observed["base"]
    expected = set()
    for end, origin in roles.items():
        for clk in ("main", "aon"):
            for edge in (("rise",) if origin == "event" else ("rise", "fall")):
                for delay in ("min", "max"):
                    role = ({"min": "removal", "max": "recovery"} if origin == "event"
                            else {"min": "hold", "max": "setup"})[delay]
                    expected.add((clk, delay + "_" + edge, end, role))
    if set(base) != expected:
        raise ValueError(f"Missing or extra base timing observations: {expected.symmetric_difference(base)}")
    runtime = {key: slack for key, slack in base.items() if roles[key[2]] != "boot"}
    for mode in modes:
        if observed[mode] != runtime:
            raise ValueError(f"Lost, introduced or changed a live timing path in {mode}")
    if observed["whole-pad-fault"]:
        raise ValueError("Whole-pad negative control did not suppress the expected paths")
    return dict(raw_observations=len(base), runtime_observations_per_mode=len(runtime),
                wrong_pad_surviving=0, bootsampler=next(pin for pin in roles if roles[pin] == "boot"))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for n in ("por-screen", "overlays", "eco", "regional-map", "output"):
        p.add_argument("--" + n, required=True, type=Path)
    args = p.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc)
    start = time.monotonic()
    por = json.loads((args.por_screen / "result.json").read_bytes())
    eco = json.loads((args.eco / "result.json").read_bytes())
    region = json.loads((args.regional_map / "result.json").read_bytes())
    directory = json.loads((args.overlays / "result.json").read_bytes())
    if por["status"] != "measured_boundary_coverage" or por["parasitics"] != "placement estimate":
        raise ValueError("Require a validated T45 placement STA setup")
    inputs = {str(q.resolve()): sha(q) for q in [Path(__file__), FIXTURE,
        args.por_screen / "result.json", args.eco / "result.json",
        args.regional_map / "result.json", args.overlays / "result.json"]}
    if not (directory["status"] == "pass" and region["status"] == "mapped"
            and sha(args.regional_map / "result.json") == eco["parent_regional_map_sha256"]):
        raise ValueError("Unbound ECO parent or mode inventory")
    # The eight production runs bind their ODB, SDC, current environment and
    # every actually loaded Liberty file. Reuse these inputs read-only.
    def pick(suffix):
        paths = [k for k in por["inputs"] if k.endswith(suffix)]
        if len(paths) != 1:
            raise ValueError("Missing or ambiguous input " + suffix)
        return paths[0]

    odb, sdc, env = (pick(ext) for ext in (".odb", ".sdc", "_env.tcl"))
    if por["inputs"][odb] != eco["odb_sha256"]:
        raise ValueError("Wrong placed database")
    libraries = [k for k in por["inputs"] if k.endswith(".lib")]
    if not libraries:
        raise ValueError("No timing libraries")
    for name in [odb, sdc, env, *libraries]:
        inputs[name] = por["inputs"][name]
    if any(sha(Path(path)) != h for path, h in inputs.items()):
        raise ValueError("Placement, libraries or analysis inputs changed before STA")
    base = Path(sdc)
    source = base.parent.parent.name.split("-")[0]
    aon = base.stem
    if source not in ("primary", "backup") or aon not in ("rc", "external"):
        raise ValueError("Unknown saved clock mode")
    modes = {m: args.overlays / values["sdc"] for m, values in directory["modes"].items()
             if m.startswith(f"{source}-{aon}-")}
    if len(modes) != 4:
        raise ValueError("Need both POR and both boot modes for this clock selection")
    mapped_sample = directory["boot_sample_pin"]
    for mode, overlay in modes.items():
        h = sha(overlay)
        if directory["modes"][mode]["sha256"] != h or overlay.read_text().count(
                f"[get_pins {{{mapped_sample}}}]") != 1:
            raise ValueError("Missing or changed generated sample branch")
        inputs[str(overlay.resolve())] = h
    canonical = args.regional_map / "canonical.json"
    inputs[str(canonical.resolve())] = sha(canonical)
    if inputs[str(canonical.resolve())] != region["checkpoint_sha256"][canonical.name]:
        raise ValueError("Unbound placed cell origins")
    parent = json.loads(canonical.read_bytes())["modules"]["DeadhorseSoc"]["cells"]
    roles = {}
    for name, cell in parent.items():
        if "__dff" not in cell["type"]:
            continue
        src = cell.get("attributes", {}).get("src", "").split("/")[-1].split(":")[0]
        if src == "BootModeStrap.sv" or src.startswith("CdcSync"):
            roles["i_chip_core.soc." + name + "/D"] = "boot" if src == "BootModeStrap.sv" else "sync"
        elif src == "CdcPulseCapture.sv" and "SETN" in cell["connections"]:
            roles["i_chip_core.soc." + name + "/SETN"] = "event"
    import librelane
    scripts = Path(librelane.__file__).resolve().parent / "scripts"
    tcl = out / "run.tcl"
    line = [f"set ::env(_TCL_ENV_IN) {{{env}}}", f"set ::env(SCRIPTS_DIR) {{{scripts}}}",
            "source $::env(SCRIPTS_DIR)/openroad/common/io.tcl",
            "set ::env(STEP_ID) PLAN06.StrapAudit", "set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 0",
            f"set ::env(DEFAULT_CORNER) {por['corner']}", "define_corners $::env(DEFAULT_CORNER)",
            *[f"read_liberty -corner $::env(DEFAULT_CORNER) {{{lib}}}" for lib in libraries],
            f"read_db {{{odb}}}", f"set ::env(_SDC_IN) {{{sdc}}}", "read_current_sdc",
            "set_global_vars", "source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl",
            'if {[grt::have_routes]} {error "Expected placement-only STA"}', "estimate_parasitics -placement",
            f"set work {{{out}}}", f"set mapped_sample {{{mapped_sample}}}",
            f"set modes {{{' '.join(sorted(modes))}}}"]
    line += [f"dict set overlays {{{key}}} {{{val.resolve()}}}" for key, val in modes.items()]
    line += [f"dict set candidate_roles {{{pin}}} {role}" for pin, role in roles.items()]
    line += [f"source {{{FIXTURE}}}"]
    tcl.write_text("\n".join(line) + "\n")
    cmd = ["openroad", "-no_init", "-threads", "4", "-exit", str(tcl)]
    with (out / "run.log").open("w") as log:
        subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True)
    if "STRAP_STA_COMPLETE" not in (out / "run.log").read_text().splitlines():
        raise ValueError("Incomplete STA execution")
    evidence = validate(out, modes)
    if any(sha(Path(path)) != h for path, h in inputs.items()):
        raise ValueError("Input changed during STA")
    result = dict(status="pass", corner=por["corner"], modes=sorted(modes), **evidence,
        command=cmd, inputs=inputs, started_utc=started.isoformat(), ended_utc=datetime.now(timezone.utc).isoformat(),
        seconds=time.monotonic()-start, artifacts={q.name: sha(q) for q in out.iterdir()})
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"PASS {len(modes)} modes, both input-delay clocks, data and asynchronous event checks, whole-pad fault")


if __name__ == "__main__":
    main()
