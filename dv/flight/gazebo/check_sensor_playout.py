"""Replay an assisted capture's measured host timing against an independent IMU FIFO."""
import argparse
import hashlib
import json
from pathlib import Path

from sensor_playout import SensorPlayout
from stream_wire import BAUD, imu


PERIOD = 2_000_000
CAPACITY = 16
# UART 8N1, one start and one stop bit for each byte, round allocation up.
SERIAL_NS = (len(imu(1, 1, 1, 0, [0]*6)) * 10_000_000_000 + BAUD - 1) // BAUD


def fifo_trial(rows, target, playout=None, outage=None, first_tick_ns=PERIOD):
    """Consume one queued record per hardware tick; never repeat or interpolate a record."""
    depth = high = misses = overflow = longest_gap = gap = consumed = 0
    low = CAPACITY
    tick = go = None
    previous_packet_end = 0
    first_misses = []
    for seq, deadline, arrival, sent in rows:
        ready = sent
        if outage and outage[0] <= ready < outage[1]:
            ready = outage[1]
        if playout:
            due = playout.due({"deadline_ns": deadline, "arrival_ns": arrival})
            ready = max(ready, due)
        packet_end = max(ready, previous_packet_end) + SERIAL_NS
        previous_packet_end = packet_end
        while tick is not None and tick <= packet_end:
            if depth:
                depth -= 1
                consumed += 1
                gap = 0
            else:
                misses += 1
                gap += 1
                longest_gap = max(gap, longest_gap)
                if len(first_misses) < 25:
                    first_misses.append({"awaiting_sample": seq, "us_since_go": (tick-go)//1000})
            low = min(low, depth)
            tick += PERIOD
        if depth == CAPACITY:
            overflow += 1
        else:
            depth += 1
            high = max(high, depth)
        if seq == target:
            go = packet_end
            tick = go + first_tick_ns
    if go is None or consumed + depth + overflow != len(rows):
        raise ValueError("incomplete FIFO accounting")
    return dict(misses=misses, overflow=overflow, longest_empty_run=longest_gap,
                minimum_after_tick=low, maximum_queued=high, consumed=consumed,
                final_depth=depth, first_misses=first_misses)


def read_capture(capture):
    rows = []
    digest = hashlib.sha256()
    with (capture/"events.jsonl").open("rb") as events:
        for line in events:
            digest.update(line)
            event = json.loads(line)
            if event["kind"] != "plant":
                continue
            state = event["state"]
            seq, deadline, arrival, sent = (event["input_seq"], state["deadline_ns"],
                                          state["arrival_ns"], event["host_ns"])
            if seq != len(rows)+1 or arrival > sent or (rows and
                    (deadline <= rows[-1][1] or arrival < rows[-1][2] or sent < rows[-1][3])):
                raise ValueError("inconsistent original source/host timing")
            rows.append((seq, deadline, arrival, sent))
    manifest = json.loads((capture/"result.json").read_bytes())
    if digest.hexdigest() != manifest["events.jsonl_sha256"]:
        raise ValueError("events file does not match the capture manifest")
    return rows, digest.hexdigest()


def check(capture):
    rows, digest = read_capture(capture)
    # Keep the original source rate discipline, relative clock drift, source lateness,
    # and actual host dispatch time. This does not predict the new closed-loop PC load.
    first = rows[0]
    late, peak_seq = max(((arrival-first[2])-(deadline-first[1]), seq)
                         for seq, deadline, arrival, sent in rows)
    if peak_seq <= 18202:
        raise ValueError("trace lacks the later peak-lateness challenge")
    stall_start = rows[peak_seq-1][3]
    receipt = {}
    for phase in (PERIOD//4, PERIOD//2, 3*PERIOD//4, PERIOD):
        legacy = fifo_trial(rows, 10, first_tick_ns=phase)
        paced = fifo_trial(rows, 14, SensorPlayout(), first_tick_ns=phase)
        stalled = fifo_trial(rows, 14, SensorPlayout(),
                             outage=(stall_start, stall_start+100_000_000), first_tick_ns=phase)
        if (legacy["longest_empty_run"] < 3 or
                not any(m["awaiting_sample"] == 18202 for m in legacy["first_misses"])):
            raise ValueError(f"direct-send replay missed the known starvation at phase {phase}")
        if paced["misses"] or paced["overflow"]:
            raise ValueError(f"corrected profile underruns/overruns at phase {phase}: {paced}")
        if stalled["longest_empty_run"] < 3:
            raise ValueError("withholding real data did not exhaust the corrected profile")
        receipt[str(phase)] = dict(direct_target10=legacy, paced_target14=paced,
                                   prolonged_outage=stalled)
    return dict(events_sha256=digest, sample_count=len(rows), peak_lateness_ns=late,
                peak_sample=peak_seq, serial_ns_per_imu=SERIAL_NS, playout_reserve_ns=SensorPlayout.reserve_ns,
                negative_outage_ns=100_000_000, phase_sweep_ns=receipt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.resolve().relative_to(Path(__file__).resolve().parents[3]/"build")
    args.output.mkdir(parents=True, exist_ok=False)
    result = {"status": "failed"}
    try:
        result.update(check(args.capture), status="passed")
        print(f"PASS {result['sample_count']} genuine sample times, four first-tick phases")
    except ValueError as problem:
        result["error"] = str(problem)
        raise
    finally:
        (args.output/"result.json").write_text(json.dumps(result, indent=2)+"\n")
