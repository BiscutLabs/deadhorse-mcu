"""Check native 10 Hz NavSat against same-timestamp independent rigid-body truth."""
import argparse
import json
import math
from pathlib import Path
import subprocess

from capture_writer import CaptureWriter
from live_plant import LivePlant, PORT
from runtime import inside


def score(trace, topic=None):
    truth, fixes = {}, {}
    previous = None
    max_age = 0
    with trace.open() as rows:
        for line in rows:
            record = json.loads(line)
            if "kind" in record and record["kind"] != "plant":
                continue
            state = record.get("state", record)
            now, stamp = state["sim_ns"], state["gnss_sim_ns"]
            truth[now] = (*state["position"][:2], *state["linear_velocity"][:2])
            if stamp is None and previous is None:
                continue
            if stamp is None or not 0 <= now-stamp < 150_000_000:
                raise ValueError("missing, delayed or future GNSS observation")
            reading = tuple(state[k] for k in ("gnss_east_m", "gnss_north_m", "gnss_east_m_s",
                             "gnss_north_m_s", "gnss_lat_deg", "gnss_lon_deg", "gnss_alt_m"))
            if not all(map(math.isfinite, reading)):
                raise ValueError("invalid GNSS observation")
            if previous is not None and stamp not in (previous, previous+100_000_000):
                raise ValueError("GNSS timestamp regressed or skipped a fix")
            if stamp == previous and fixes[stamp] != reading:
                raise ValueError("retained GNSS data changed without a new fix")
            fixes[stamp], previous = reading, stamp
            max_age = max(max_age, now-stamp)
    matched = sorted(truth.keys() & fixes.keys())
    if len(matched) < 10 or len(fixes)-len(matched) > 1:
        raise ValueError("insufficient timestamp-matched GNSS and truth")
    for i in range(4):
        axis = [truth[t][i] for t in matched]
        if max(axis)-min(axis) < .2:
            raise ValueError("capture must exercise both horizontal position and velocity axes")
    errors = [max(abs(truth[t][i]-fixes[t][i]) for t in matched) for i in range(4)]
    if max(errors) > .05:
        raise ValueError(f"GNSS component differs from time-matched truth: {errors}")
    result = dict(states=len(truth), fixes=len(fixes), matched=len(matched), max_age_ms=max_age/1e6,
                  gnss_period_ms=100, max_position_error_m=errors[:2], max_velocity_error_m_s=errors[2:])
    if topic:
        echoes = []
        with topic.open() as rows:
            for line in rows:
                msg = json.loads(line)
                clock = msg["header"]["stamp"]
                t = int(clock.get("sec", 0))*1_000_000_000+clock.get("nsec", 0)
                if not matched[0] <= t <= matched[-1]:
                    continue
                data = tuple(msg.get(k, 0.) for k in ("velocityEast", "velocityNorth", "latitudeDeg",
                                                       "longitudeDeg", "altitude"))
                if t not in fixes or data != fixes[t][2:]:
                    raise ValueError("UDP differs from the original native NavSat publication")
                echoes.append(t)
        if len(echoes)<10 or echoes!=list(range(echoes[0], echoes[-1]+1, 100_000_000)):
            raise ValueError("insufficient contiguous native GNSS topic evidence")
        result["matched_native_topic_messages"] = len(echoes)
    return result


def collect(folder, token):
    plant = LivePlant(folder, gui=False, navigation=True)
    plant.token = token
    plant.connect(PORT)
    try:
        with (folder/"topic.log").open("x") as echo, CaptureWriter(folder/"observations.jsonl") as sink:
            topic = subprocess.Popen(["gz","topic","-e","-t","/stallion/gnss","--json-output"], stdout=echo)
            try:
                for tick in range(2400):
                    state = plant.recv()
                    sink.write(json.dumps(state)+"\n")
                    if tick % 2 == 0:
                        # External open-loop bench stimulus excites both geographic axes.
                        thrust = (1470,1470,1376,1000,2000) if tick < 400 else (1462,1478,1376,1110,1890)
                        plant.pwm(tick//2+1, (*thrust,1500,1500,1500,1500))
            finally:
                topic.terminate()
                topic.wait()
    finally:
        plant.sock.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path, metavar="OUTPUT_DIRECTORY")
    mode.add_argument("--check", type=Path, metavar="TRACE_JSONL")
    parser.add_argument("--topic", type=Path, help="independent gz topic --json-output log")
    parser.add_argument("--guest-token", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.guest_token:
        collect(args.capture, args.guest_token)
    elif args.capture:
        folder = args.capture.resolve()
        plant = LivePlant(folder, gui=False, navigation=True)
        try:
            plant.start_server(publish_port=False)
            plant.runtime.execute("python3","-B",inside(Path(__file__)),"--capture",inside(folder),
                                  "--guest-token",str(plant.token))
        finally:
            plant.close()
        result = score(folder/"observations.jsonl", folder/"topic.log")
        (folder/"gnss-check.json").write_text(json.dumps(result,indent=2)+"\n")
        print(json.dumps(result, indent=2))
    else:
        print(json.dumps(score(args.check, args.topic), indent=2))
