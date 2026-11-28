"""Decode the pinned GPL-0323 test from np/updateNextIter level-1 debug output.

Requires the native region roster, exact edge order and all six fields for
every active region. Rounded overflow values can make attribution ambiguous.
"""
import argparse
from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
import re
import struct


FIELDS = ("PreviousHPWL", "NewHPWL", "PhiCoef", "Gradient", "Phi", "Overflow")
DEBUG = re.compile(r"^\[DEBUG GPL-updateNextIter\] (\w+): (\S+)$")
PERIODIC = re.compile(r"^\s*(\d+)\s*\|\s*([\d.]+)\s*\|[^|]+\|\s*[-+\d.]+%\s*\|[^|]+\|\s*(?:\(([^)]+)\))?\s*$")
INIT = re.compile(r"^\[INFO GPL-0033\] ---- Initialize Nesterov Region: (\S+)$")
FINISHED = re.compile(r"^\[INFO GPL-1016\] Region '([^']+)' placement finished at iteration (\d+)$")
TOP_DONE = re.compile(r"^\[INFO GPL-1001\] Global placement finished at iteration (\d+)$")


def require(value, message):
    if not value:
        raise ValueError(message)


def f32(value):
    return struct.unpack("!f", struct.pack("!f", value))[0]


def interval(text):
    """Conservative preimage of fmt {:g} with six significant digits."""
    v = float(text)
    require(math.isfinite(v) and v >= 0, "invalid overflow")
    if v == 0:
        return 0., 0.
    error = 0.500001 * 10 ** (math.floor(math.log10(v)) - 5)
    return max(0., v-error), v+error


@dataclass
class Region:
    name: str
    # All potentially minimal values and their associated exact integer HPWL.
    candidates: dict = field(default_factory=dict)
    min_high: float = math.inf
    current: tuple = ()
    active: bool = True

    def reset_min(self):
        self.candidates.clear()
        self.min_high = math.inf

    def sample(self, i, overflow, hpwl):
        low, high = interval(overflow)
        self.current = (low, high, hpwl)
        if i <= 50 or low > self.min_high:
            return
        self.min_high = min(self.min_high, high)
        self.candidates = {k: v for k, v in self.candidates.items() if k[0] <= self.min_high}
        key = (low, high)
        prior_low, prior_high = self.candidates.get(key, (hpwl, hpwl))
        self.candidates[key] = min(prior_low, hpwl), max(prior_high, hpwl)

    def predicates(self):
        if not self.candidates:
            return False, False
        lo, hi, hpwl = self.current
        min_low = min(c[0] for c in self.candidates)
        # prev_hpwl_ is int64; both operands compare as float in pinned GPL.
        highest = max(v[1] for v in self.candidates.values())
        lowest = min(v[0] for v in self.candidates.values())
        must = (hi < f32(.2) and f32(lo-self.min_high) >= f32(.02)
                and f32(f32(highest) * f32(1.2)) < f32(hpwl))
        may = (lo < f32(.2) and f32(hi-min_low) >= f32(.02)
               and f32(f32(lowest) * f32(1.2)) < f32(hpwl))
        return must, may


def decode(lines):
    roster = {}
    iteration = -1
    collecting = pending_check = route_call = False
    active = []
    fields = []
    idx = 0
    anchor = None
    warnings = 0
    frames = resets = 0
    trigger = None
    terminal = None

    def checked(expected):
        nonlocal pending_check
        require(pending_check, "missing iteration before divergence check")
        definite, possible = [], []
        for r in roster.values():
            must, may = r.predicates()
            if must:
                definite.append(r.name)
            if may:
                possible.append(r.name)
        require(len(definite) <= expected <= len(possible), "warning count contradicts decoded bounds")
        pending_check = False
        return definite, possible

    for n, line in enumerate(lines, 1):
        line = line.rstrip()
        try:
            if m := INIT.fullmatch(line):
                name = m[1]
                require(iteration < 0 and name not in roster, "invalid initial roster")
                roster[name] = Region(name)
            elif line.startswith("[DEBUG GPL-np] NumBackTrak:"):
                if pending_check:
                    checked(0)
                require(roster and not collecting and not route_call and not warnings and not trigger,
                        "incomplete iteration or unrecognized routability/reset transition")
                collecting = True
                iteration += 1
                active = [r for r in roster.values() if r.active]
                idx, fields, anchor, shared_hpwl = 0, [], None, None
            elif m := PERIODIC.fullmatch(line):
                require(collecting and idx < len(active) and not fields and anchor is None,
                        "unexpected periodic sample")
                require(int(m[1]) == iteration and iteration % 10 == 0 and
                        (m[3] or "Top-level") == active[idx].name, "periodic roster or iteration mismatch")
                anchor = float(m[2])
            elif m := DEBUG.fullmatch(line):
                require(collecting and idx < len(active) and m[1] == FIELDS[len(fields)],
                        "missing, repeated or unordered native debug field")
                fields.append(m[2])
                if len(fields) == len(FIELDS):
                    r = active[idx]
                    hpwl = int(fields[1])
                    require(shared_hpwl in (None, hpwl), "cross-region chip HPWL mismatch")
                    require(not r.current or int(fields[0]) == r.current[2], "previous HPWL is discontinuous")
                    shared_hpwl = hpwl
                    if iteration % 10 == 0:
                        lo, hi = interval(fields[-1])
                        require(anchor is not None and lo <= anchor+.000050001 and hi >= anchor-.000050001,
                                "debug overflow differs from named sample")
                    r.sample(iteration, fields[-1], hpwl)
                    idx, fields, anchor = idx + 1, [], None
            elif line.startswith("[DEBUG GPL-np] NewWireLengthCoef:") and iteration >= 0:
                require(collecting and idx == len(active) and not fields and anchor is None,
                        "incomplete per-region frame")
                frames += 1
                collecting, pending_check = False, True
            elif "[WARNING GPL-0323]" in line:
                require(pending_check, "warning outside native check window")
                warnings += 1
            elif "[WARNING GPL-0324]" in line:
                raise ValueError("separate GPL-0324 branch present")
            elif m := re.fullmatch(r"Divergence occured in (\d+) regions\.", line):
                require(warnings == int(m[1]) > 0, "unsupported or incomplete warning evidence")
                definite, possible = checked(warnings)
                trigger = dict(iteration=iteration, warning_count=warnings, definite=definite, possible=possible)
            elif "[INFO GPL-0040]" in line:
                if pending_check:
                    checked(0)
                require(not route_call, "unmatched routability call")
                route_call = True
            elif re.search(r"\[INFO GPL-00(?:87|89|90)\]",line):
                require(route_call, "routability result without call")
                if "[INFO GPL-0090]" not in line:
                    for r in roster.values():
                        r.reset_min()
                    resets += 1
                route_call = False
            elif (m := FINISHED.fullmatch(line)) or (m := TOP_DONE.fullmatch(line)):
                if pending_check:
                    checked(0)
                name = m[1] if m.re is FINISHED else "Top-level"
                require(not collecting and name in roster and roster[name].active and
                        int(m.groups()[-1]) == iteration, "invalid completion")
                roster[name].active = False
            elif "[ERROR GPL-0307]" in line:
                require(trigger and not terminal, "terminal divergence without matched native warning")
                terminal = "GPL-0307"
            elif re.search(r"\[(?:ERROR|FATAL) ", line):
                raise ValueError("different failing branch/tool")
        except (ValueError, IndexError) as exc:
            raise ValueError(f"line {n}: {exc}") from exc
    if pending_check:
        checked(0)
    require(frames and not collecting and not route_call, "no complete native trace")
    require((terminal and trigger) or (not warnings and all(not r.active for r in roster.values())),
            "unconfirmed terminal outcome or incomplete trace")
    status = "no_warning"
    if trigger:
        status = "identified" if trigger["definite"] == trigger["possible"] else "ambiguous"
    return dict(status=status, warning=trigger, completed_iterations=frames, reset_min_calls=resets,
                region_count=len(roster))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    digest = hashlib.sha256()
    def hashed_lines(stream):
        for data in stream:
            digest.update(data)
            yield data.decode()
    with args.log.open("rb") as src:
        result = decode(hashed_lines(src))
    result["log_sha256"] = digest.hexdigest()
    with args.output.open("x") as dst:
        json.dump(result,dst,indent=2)
        dst.write("\n")
    print(result["status"],result["warning"])
    return int(result["status"] == "ambiguous")


if __name__ == "__main__":
    raise SystemExit(main())
