"""Check response and arbitrary-address byte integrity on the actual 4096-word FW14 bank."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/"tools"))
from formal import validate_job


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    out = parser.parse_args().output.resolve()
    out.relative_to(ROOT/"build")
    out.mkdir(parents=True, exist_ok=False)
    subprocess.run([sys.executable, "tools/sbt.py",
                    f'set hw / Test / unmanagedSources ++= Seq(file("{HERE.parent}/BenchRuntimeRam.scala"), file("{HERE}/RuntimeRamFormal.scala"))',
                    f"hw/Test/runMain deadhorse.flight.EmitRuntimeRamFormal {out}"], check=True)
    for label, mode, variant in (("cover", "cover", "normal"), ("negative", "bmc", "corrupt"), ("bounded", "bmc", "normal")):
        files = sorted((out/variant).glob("*.sv"))
        script = out/(label+".sby")
        script.write_text("\n".join(["[options]", "mode "+mode, "depth 12", "timeout 120", "[engines]", "smtbmc bitwuzla",
            "[script]", "read_slang --top RuntimeRamFormal "+" ".join(p.name for p in files),
            "prep -top RuntimeRamFormal -flatten", "fminit -seq reset 1,0", "async2sync", "chformal -lower",
            "select -assert-count 7 t:$assert", "select -assert-count 2 t:$cover", "[files]", *map(str, files)]))
        job = out/label
        rc = subprocess.run(["sby","-d",str(job),str(script)]).returncode
        status = (job/"status").read_text().split()[0]
        validate_job(job, label if label == "negative" else mode, rc, status)
        print(f"{label}: {status}", flush=True)


if __name__ == "__main__":
    main()
