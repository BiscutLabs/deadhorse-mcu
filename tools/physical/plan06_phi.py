"""Generate the one-step placement config and check its native argv without placing a design."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

import librelane
from librelane.steps import openroad

ROOT = Path(__file__).resolve().parents[2]
REV = "dcf36133a369abc8f3c5e5738cd4d82e4903c0e0"
GPL = "b293515d3bf5ac4bdd45498f9de9d842926f16eeb078c78ec48bfc683dffb547"
KEY = "PL_MAX_PHI_COEFFICIENT"
STEP = "OpenROAD.GlobalPlacement"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--previous-step", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    cfg, previous, out = [v.resolve() for v in (args.config, args.previous_step, args.output)]
    for path in (cfg, previous, out):
        path.relative_to(ROOT/"build")
    out.mkdir(parents=True, exist_ok=False)
    gpl = Path(librelane.__file__).parent/"scripts/openroad/gpl.tcl"
    if sha(gpl) != GPL or KEY not in {v.name for v in openroad.GlobalPlacement.config_vars}:
        raise ValueError("Unmatched pinned LibreLane global placement configuration")
    version = subprocess.check_output(["openroad", "-version"], text=True).strip()
    if REV not in version or not previous.name.endswith("-openroad-globalplacement"):
        raise ValueError("Unmatched pinned OpenROAD or previous placement step")
    original = json.loads(cfg.read_bytes())
    if KEY in original:
        raise ValueError("Prior config overrides default coefficient")
    candidate = out/"config.json"
    candidate.write_text(json.dumps({**original, KEY: 1.02}, indent=2) + "\n")
    env = previous/"_env.tcl"
    log = previous/"openroad-globalplacement.log"
    historical, = [s.removeprefix("+ global_placement ").split() for s in log.read_text().splitlines()
                   if s.startswith("+ global_placement ")]
    commands = {}
    # Execute the exact argument-producing portion of the pinned LibreLane Tcl.
    # Only routing setup calls are stubbed; they have no access to the local argv.
    original_script = gpl.read_text()
    section = original_script[original_script.index("set arg_list [list]"):
                              original_script.index("log_cmd global_placement {*}$arg_list")]
    common = gpl.parent/"common/io.tcl"
    io = common.read_text()
    helper_start = io.index("proc append_if_exists_argument ")
    helper = io[helper_start:io.index("\n}", helper_start)+2]
    for tag, val in (("previous", None), ("candidate", json.loads(candidate.read_bytes())[KEY])):
        script = out/(tag+".tcl")
        script.write_text(f"""source {{{env}}}
if {{[info exists ::env({KEY})]}} {{error "Historical phi override"}}
set ::env(SCRIPTS_DIR) {{{gpl.parents[1]}}}
""" + (f"set ::env({KEY}) {val}\n" if val else "") + helper + """
rename source original_source
proc source {path} {
    if {[file tail $path] ni {set_rc.tcl set_routing_layers.tcl set_layer_adjustments.tcl}} {error "Unexpected source $path"}
}
proc set_macro_extension {value} {}
""" + section + """
puts "COMMAND $arg_list"
# Exercise the production Tcl option parser and stop at the C++ boundary.
foreach impl {replace_initial_place_cmd replace_incremental_place_cmd replace_nesterov_place_cmd} {
    rename gpl::$impl gpl::original_$impl
    proc gpl::$impl {keys flags} {
        puts "PARSED [lsort -stride 2 -index 0 $keys] FLAGS [lsort -stride 2 -index 0 $flags]"
        return -code error PHI_PARSE_COMPLETE
    }
}
if {![catch {global_placement {*}$arg_list} result] || $result ne "PHI_PARSE_COMPLETE"} {error "Unexpected parser result $result"}
exit
""")
        text = subprocess.check_output(["openroad", "-no_init", "-exit", str(script)],
                                       text=True, stderr=subprocess.STDOUT)
        (out/(tag+".log")).write_text(text)
        cmds = [s[8:].split() for s in text.splitlines() if s.startswith("COMMAND ")]
        parsed = [s[7:] for s in text.splitlines() if s.startswith("PARSED ")]
        if len(cmds) != 1 or len(parsed) != 1:
            raise ValueError("Native parser did not report the placement request")
        commands[tag] = dict(argv=cmds[0], parser=parsed[0])
    base = commands["previous"]["argv"]
    actual = commands["candidate"]["argv"].copy()
    i = actual.index("-max_phi_coef")
    added = actual[i:i+2]
    del actual[i:i+2]
    if (base != historical or actual != base or added != ["-max_phi_coef", "1.02"] or
            "-max_phi_coef 1.02" not in commands["candidate"]["parser"]):
        raise ValueError("Unexpected global_placement argv delta")
    record = dict(status="verified_arguments_only", only_step=STEP, from_step=STEP, to_step=STEP,
                  version=version, librelane=str(librelane.__version__), commands=commands,
                  pinned_default_source=f"https://github.com/The-OpenROAD-Project/OpenROAD/blob/{REV}/src/gpl/include/gpl/Replace.h",
                  input_sha256={str(q): sha(q) for q in (cfg, env, log, gpl, common, Path(__file__))},
                  config_sha256=sha(candidate))
    (out/"result.json").write_text(json.dumps(record, indent=2)+"\n")
    print(commands)


if __name__ == "__main__":
    main()
