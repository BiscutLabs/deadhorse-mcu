"""Replay original pilot channels at captured UART1 epochs with live Gazebo sensors."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from assisted_pilot import AssistedRadio
from realtime_audit import packets, rc_channels
from stream_link import observation


@dataclass(frozen=True)
class IncidentCommand:
    sequence: int
    start_us: int
    elapsed_us: int
    channels: tuple
    phase: str


class IncidentRadio:
    def __init__(self, commands):
        self.commands = commands
        self.index = 0
        self.extension = AssistedRadio()
        self.phase = "incident-disarmed"
        self.diagnostics = {}
        # Leave enough time after the last input for ordinary receiver and actuator latching.
        self.duration_s = commands[-1].elapsed_us/1e6 + .15

    @classmethod
    def from_capture(cls, folder):
        folder = Path(folder)
        meta = json.loads((folder/"result.json").read_bytes())
        if meta["source"] != "xbox-assisted":
            raise ValueError("expected an original assisted Xbox capture")
        trace, wire = folder/"events.jsonl", folder/"uart.wire"
        for path in (trace, wire):
            with path.open("rb") as file:
                if hashlib.file_digest(file,"sha256").hexdigest() != meta[path.name+"_sha256"]:
                    raise ValueError(f"incident source digest differs for {path.name}")
        intent = []
        with trace.open() as rows:
            for line in rows:
                row = json.loads(line)
                if row["kind"] == "pilot":
                    intent.append((row["seq"], row["frame"], row["phase"]))
        commands = []
        origin = None
        for _, packet in packets(wire,b"R",meta["session"]):
            if packet["kind"] != 0x84:
                continue
            r = observation(packet)
            seq, start = r["seq"], r["start_us"]
            channels = tuple(rc_channels(bytes.fromhex(r["frame"]))[:7])
            if len(commands) < len(intent):
                declared_seq, frame, phase = intent[len(commands)]
                if (seq != len(commands)+1 or seq != declared_seq or r["frame"] != frame
                        or phase not in ("armed","disarmed")):
                    raise ValueError("original pilot intent differs from captured UART input")
            elif seq == 0xfffffffe and len(commands) == len(intent) and channels[4] == 172:
                phase = "emergency"
            else:
                raise ValueError("unattributed original physical receiver frame")
            if origin is None:
                origin = start
            elapsed = (start-origin) & 0xffffffff
            if commands and elapsed-commands[-1].elapsed_us < 2000:
                raise ValueError("receiver timing cannot be replayed at distinct 2 ms epochs")
            commands.append(IncidentCommand(seq,start,elapsed,channels,"incident-"+phase))
        if not intent or len(commands) < len(intent):
            raise ValueError("original pilot traffic is missing physical UART evidence")
        return cls(commands)

    @property
    def next_due_s(self):
        return self.commands[self.index].elapsed_us/1e6 if self.index<len(self.commands) else float("inf")

    def sample_pilot(self, seconds, state):
        if seconds < self.next_due_s:
            return self.phase, None
        command = self.commands[self.index]
        self.index += 1
        self.phase = command.phase
        frame = self.extension.frame_for(command.channels,state)
        self.diagnostics = dict(self.extension.diagnostics, incident_seq=command.sequence,
                                incident_origin_us=self.commands[0].start_us, incident_start_us=command.start_us,
                                incident_elapsed_us=command.elapsed_us)
        return self.phase, frame
