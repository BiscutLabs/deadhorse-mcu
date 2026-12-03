"""Expand the actual routed CDC report into exact endpoint groups for Vivado."""
import argparse
from collections import defaultdict
from pathlib import Path
import re


def endpoints(path):
    groups = defaultdict(set)
    source = destination = None
    for line in path.read_text().splitlines():
        if line.startswith("Source Clock:"):
            source = line.partition(":")[2].strip()
        elif line.startswith("Destination Clock:"):
            destination = line.partition(":")[2].strip()
        elif re.match(r"^\s*\d+\s+CDC-\d+\s+Critical\b", line):
            clocks = {"main8", "aon", "por", "mmcm48", "tck"}
            if source not in clocks or destination not in clocks:
                raise ValueError(f"Unreviewed clock pair {source} -> {destination}")
            pin = line.split()[-1]
            if not re.fullmatch(r"[\w./\[\]:-]+", pin):
                raise ValueError(f"Unrecognized endpoint {pin!r}")
            span = re.search(r"\[(\d+):(\d+)\]", pin)
            if span:
                high, low = map(int, span.groups())
                if high < low:
                    raise ValueError(f"Unexpected bit ordering in {pin}")
                pins = [pin[:span.start()] + f"[{i}]" + pin[span.end():] for i in range(low, high + 1)]
            else:
                pins = [pin]
            groups[source, destination].update(pins)
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    groups = endpoints(args.report)
    if not groups:
        raise ValueError("No critical CDC rows to characterize")
    output = args.output.resolve()
    output.relative_to(Path(__file__).resolve().parents[3] / "build")
    lines = []
    for (source, destination), pins in sorted(groups.items()):
        # External TCK is genuinely unrelated and requires structural checks.
        if "tck" in (source, destination):
            continue
        names = " ".join("{" + pin + "}" for pin in sorted(pins))
        lines.append(f"set ends({source},{destination}) [list {names}]")
    output.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
