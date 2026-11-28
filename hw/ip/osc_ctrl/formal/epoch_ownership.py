"""One scoped T33 triage round on the shared-clear production parameterization."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from tools.formal import assertion_names, property_guards, validate_job


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def main(output):
    out = (ROOT / output).resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    formal = Path(__file__).parent
    gate_model = ROOT / "hw/vendor/ibex_ref/vendor/lowrisc_ip/ip/prim_generic/rtl/prim_generic_clock_gating.sv"
    paths = [Path(__file__), formal / "EpochOwnership.scala", ROOT / "tools/formal.py",
             ROOT / "tools/sbt.py", ROOT / "tools/env/lock.json", ROOT / "build.sbt", gate_model,
             *sorted((ROOT / "hw/lib/src/main/scala").rglob("*.scala")),
             *sorted((formal.parent / "src/main/scala").rglob("*.scala"))]
    def hashes():
        return {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}

    result = {"started_utc": now(), "source_sha256": hashes(), "jobs": [],
              "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "assumptions": ["Initially reset_n low, thereafter arbitrary. All inputs/clocks arbitrary."],
              "scope": "Source-local shared-clear counter and gate executor; the functional ICG is digital."}
    def run(cmd, label):
        start, started = time.monotonic(), now()
        with (out / f"{label}.log").open("w") as stream:
            rc = subprocess.run(cmd, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT,
                                timeout=180).returncode
        return dict(command=cmd, returncode=rc, seconds=time.monotonic()-start,
                    started_utc=started, ended_utc=now())

    try:
        result["emission"] = run([sys.executable, "tools/sbt.py",
            f'set hw / Compile / unmanagedSourceDirectories += file("{formal}")',
            f"hw/runMain deadhorse.osc_ctrl.EmitEpochOwnership {out}/emit"], "emission")
        if result["emission"]["returncode"]:
            raise RuntimeError("Formal fixture emission failed")
        for block, top, count in (("startup", "StartupEdgeOwnership", 4),
                                  ("shutdown", "ShutdownGateOwnership", 6)):
            startup = block == "startup"
            names = assertion_names(count)
            for mode, variant in (("prove", "correct"), ("cover", "correct"), ("bmc", "fault")):
                label = f"{block}-{mode}"
                files = sorted((out / "emit" / f"{block}-{variant}").glob("*.sv"))
                if not startup:
                    files.append(gate_model)
                script = ["read_slang --top " + top + " " + " ".join(p.name for p in files),
                          f"prep -top {top} -flatten"]
                if startup:
                    for monitor, register in (("observedRemaining","d.remaining"), ("observedActive","d.active")):
                        script.extend([f"select -assert-count 1 w:{register}",
                                       f"select -assert-count 1 i:{monitor}",
                                       f"delete -input w:{monitor}",
                                       f"connect -set {monitor} {register}"])
                    # All four operands are state predicates. Check them at
                    # every global step, including arbitrarily long intervals
                    # without a source edge. Covers still sample source edges.
                    script.extend(["check -assert", "opt_clean",
                                   f"select -assert-count {count} c:assert__chisel3_builtin*",
                                   "setparam -set TRG_ENABLE 0 c:assert__chisel3_builtin*"])
                script.extend(["fminit -seq reset_n 0,'z", "clk2fflogic", "chformal -lower",
                               *property_guards("assert", names), "select -assert-count 1 t:$assume",
                               "select -assert-count 3 t:$cover"])
                if mode == "bmc":
                    # Require the fault to reach the behavioral claim itself.
                    # Strengthening assertions remain active in the positive job.
                    script.extend("chformal -assert -remove c:" + name for name in names[:-1])
                    script.extend(["opt_clean", *property_guards("assert", names[-1:])])
                engine = ("smtbmc yices" if startup else "abc pdr") if mode == "prove" else "btor btormc"
                # k=6 establishes an unbounded proof only if base AND induction pass.
                depth = 6 if startup and mode == "prove" else 128
                job = out / f"{label}.sby"
                job.write_text("\n".join(["[options]", f"mode {mode}", "multiclock on",
                    f"depth {depth}", "timeout 120", "[engines]", engine, "[script]", *script,
                    "[files]", *map(str, files), ""]))
                row = run(["sby", "-d", str(out / label), str(job)], label)
                path = out / label / "status"
                status = path.read_text().split()[0] if path.exists() else "ERROR"
                row.update(name=label, engine=engine, depth=depth, solver_status=status,
                           model_sha256={p.name: digest(p) for p in files})
                result["jobs"].append(row)
                if status in ("TIMEOUT", "UNKNOWN"):
                    row["outcome"] = "unresolved"
                else:
                    kind = {"prove":"proof", "bmc":"negative", "cover":"cover"}[mode]
                    row["fault_identities"] = validate_job(out / label, kind, row["returncode"], status,
                                                           {names[-1]} if mode == "bmc" else None)
                    row["outcome"] = {"prove":"proved", "bmc":"fault_rejected", "cover":"covered"}[mode]
                print(label, row["outcome"], flush=True)
        if hashes() != result["source_sha256"]:
            raise RuntimeError("Proof input changed during the run")
        result["status"] = "unresolved" if any(j["outcome"] == "unresolved" for j in result["jobs"]) else "pass"
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        result.update(status="failed", error=str(error))
    result["ended_utc"] = now()
    result["artifact_sha256"] = {p.relative_to(out).as_posix(): digest(p) for p in out.rglob("*") if p.is_file()}
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(result["status"], result.get("error", ""), flush=True)
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    sys.exit(main(parser.parse_args().output))
