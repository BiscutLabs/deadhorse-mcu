"""Pin-level Verilator check and queue proof for the external FPGA HIL peripheral."""
import argparse
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from formal import validate_job


def run(output, streaming=False):
    output.relative_to(ROOT / "build")
    output.mkdir(parents=True, exist_ok=False)

    def command(label, argv):
        with (output / (label + ".log")).open("w") as log:
            subprocess.run(argv, cwd=ROOT, check=True, stdout=log, stderr=subprocess.STDOUT)

    top = "StreamBench" if streaming else "GazeboBench"
    formal = "StreamFormal" if streaming else "GazeboQueueFormal"
    command("emit", [sys.executable, "tools/sbt.py",
                     f'set hw / Test / unmanagedSources += file("{HERE}/{top}.scala")',
                     f"hw/Test/runMain deadhorse.flight.Emit{top} {output}/emit",
                     f"hw/Test/runMain deadhorse.flight.Emit{formal} {output}/formal"])
    mdir = output / "verilated"
    command("verilate", ["verilator", "-Wno-fatal", "--cc", "--exe", "--build", "-j", "3",
                         "--top-module", top, "--Mdir", str(mdir), f"-I{output}/emit",
                         str(output / "emit" / (top + ".sv")), str(HERE / ("stream_test.cpp" if streaming else "fixture_test.cpp"))])
    capture = output / "stream-wire.bin"
    command("pins", [str(mdir / ("V" + top)), *([str(capture)] if streaming else [])])
    if streaming:
        from stream_wire import StreamDecoder, RC_READ, SPI_READ, STATUS_REPLY
        decoder = StreamDecoder()
        raw = capture.read_bytes()
        events = [p for i in range(0,len(raw),7) for p in decoder.feed(raw[i:i+7])]
        if decoder.buffer or not {STATUS_REPLY, RC_READ, SPI_READ} <= {p['kind'] for p in events}:
            raise ValueError("Incomplete captured events in host streaming decoder")
        if len([p for p in events if p['kind'] == RC_READ and p['seq'] == 19 and len(p['payload']) == 10]) != 1:
            raise ValueError("Missing host-decoded short radio observation")
    for name, mode, variant in [("cover", "cover", "normal"), ("negative", "bmc", "corrupt"),
                                 ("queue", "prove", "normal")]:
        sources = sorted((output / "formal" / variant).glob("*.sv"))
        plan = output / (name + ".sby")
        job = output / name
        formal_top = "StreamFifo" if streaming else top
        reset = "reset 1,0" if streaming else "up 0,1"
        plan.write_text("\n".join(["[options]", "mode " + mode, "depth 23" if streaming else "depth 10", "timeout 120",
                                  "[engines]", "smtbmc bitwuzla", "[script]",
                                  f"read_slang --top {formal_top} " + " ".join(p.name for p in sources),
                                  f"prep -top {formal_top} -flatten", "fminit -seq " + reset,
                                  "async2sync", "chformal -lower", f"select -assert-count {4 if streaming else 5} t:$assert",
                                  "select -assert-count 2 t:$cover", "[files]", *map(str, sources)]))
        with (output / (name + ".log")).open("w") as log:
            rc = subprocess.run(["sby", "-d", str(job), str(plan)], cwd=ROOT,
                                stdout=log, stderr=subprocess.STDOUT).returncode
        status = (job / "status").read_text().split()[0]
        validate_job(job, "negative" if name == "negative" else mode, rc, status)
        print(f"{name}: {status}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--stream", action="store_true")
    args = parser.parse_args()
    run(args.output.resolve(), args.stream)
