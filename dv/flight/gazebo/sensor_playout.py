"""Pace genuine, ordered Gazebo samples to the board from an upstream time reserve."""
from array import array
import json
import time


def source_delays(capture):
    """Replay measured source/host lateness by sample index, independent of the new physics."""
    delays = array("q")
    first = None
    with (capture / "events.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            if row["kind"] == "plant":
                if row["input_seq"] != len(delays)+1:
                    raise ValueError("incident sensor inputs out of order")
                offset = row["host_ns"] - row["state"]["deadline_ns"]
                if first is None:
                    first = offset
                delays.append(max(0, offset-first))
    if not delays:
        raise ValueError("incident has no original sensor timing")
    return delays


class SensorPlayout:
    # The incident's host arrival lateness reached 45.5 ms (check_sensor_playout).
    # Hold 32 ms upstream of the board's nominal 28 ms FIFO operating point.
    reserve_ns = 32_000_000

    def __init__(self, delays=()):
        self.origin_deadline = None
        self.origin_host = None
        self.delays = delays
        self.count = 0

    def due(self, state):
        if self.origin_deadline is None:
            self.origin_deadline = state["deadline_ns"]
            self.origin_host = state["arrival_ns"]
        return self.origin_host + self.reserve_ns + (state["deadline_ns"] - self.origin_deadline)

    def release(self, state):
        due = self.due(state)
        record = dict(playout_due_ns=due, playout_origin_host_ns=self.origin_host,
                      playout_origin_deadline_ns=self.origin_deadline)
        ready = due
        if self.count < len(self.delays):
            available = due - self.reserve_ns + self.delays[self.count]
            ready = max(due, available)
            record["incident_sensor_available_ns"] = available
        self.count += 1
        remaining = ready - time.perf_counter_ns()
        while remaining > 0:
            time.sleep(remaining/1e9)
            remaining = ready - time.perf_counter_ns()
        return record
