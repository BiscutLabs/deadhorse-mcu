"""Inspect the Boolean functions and timing reported by the routed FPGA."""

from itertools import product


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


class Inventory:
    def __init__(self, source):
        self.nodes = {}
        self.wires = {}
        self.stages = {}
        self.fanout = {}
        self.timing = {}
        self.reset_arcs = {}
        self.coverage = {}
        self.pad_arcs = {}
        self.clocks = {}
        self.device = ""
        for line in source.read_text().splitlines():
            kind, pin, *args = line.split("\t")
            if kind in {"REG", "LUT", "CONST", "PAD"}:
                self.nodes[pin] = (kind, args)
            elif kind == "WIRE":
                self.wires[pin] = args[0]
            elif kind in {"STAGE", "STRAP", "EVENT"}:
                self.stages[pin] = args
            elif kind == "FAN":
                self.fanout[pin] = set(args)
            elif kind == "TIME":
                destination, direction, requirement, slack, delay, exception = args
                require(float(slack) >= 0, f"Negative constrained slack at {destination}: {slack}")
                self.timing[pin, destination, direction] = (float(requirement), float(slack),
                                                             float(delay), exception)
            elif kind == "DEVICE":
                self.device = pin
            elif kind == "CLOCK":
                self.clocks[pin] = float(args[0])
            elif kind in {"RESET_ARC", "PAD_ARC"}:
                destination, edge, delay, corner = args
                require(corner == "Slow", f"Missing slow-corner bound on {destination}")
                arcs = self.reset_arcs if kind == "RESET_ARC" else self.pad_arcs
                require(float(delay) > 0, f"Invalid physical delay at {destination}")
                arcs[pin, destination, edge] = float(delay)
            elif kind != "FANCOUNT":
                raise ValueError(f"Unsupported or untimed path: {line}")
        require(self.timing and self.reset_arcs, "Missing routed timing evidence")

    def leaves(self, pin):
        kind, args = self.nodes[pin]
        if kind in {"REG", "PAD"}:
            return {pin}
        if kind == "CONST":
            return set()
        return set().union(*(self.leaves(driver) for driver in args[2:]))

    def value(self, pin, assignments):
        kind, args = self.nodes[pin]
        if kind in {"REG", "PAD"}:
            return assignments[pin]
        if kind == "CONST":
            return int(args[0] == "VCC")
        lut = int(args[1].split("'h")[1], 16)
        index = sum(self.value(driver, assignments) << i for i, driver in enumerate(args[2:]))
        return (lut >> index) & 1

    def check(self, endpoint, inputs, expected):
        source = self.wires[endpoint]
        require(self.leaves(source) == set(inputs), f"Unexpected cone at {endpoint}")
        for bits in product((0, 1), repeat=len(inputs)):
            actual = self.value(source, dict(zip(inputs, bits)))
            require(actual == expected(*bits), f"Wrong LUT truth table at {endpoint}, inputs {bits}")

    def pair(self, first, second, clock, msb_clear):
        for cell in (first, second):
            require(self.stages[cell] == ["FDCE", clock, "1"], f"Unqualified stage {cell}")
            self.check(cell + "/CE", [], lambda: 1)
            if msb_clear:
                self.check(cell + "/CLR", [msb_clear], lambda released: not released)
        require(self.fanout[first + "/Q"] == {second + "/D"}, f"First-stage fanout at {first}")
        for direction in ("min", "max"):
            require((first + "/C", second + "/D", direction) in self.timing,
                    f"Missing {direction} timing for {first} to {second}")

    def cover(self, endpoint, rule, source_clocks, destination_clock):
        require(endpoint not in self.coverage, f"Duplicate checker coverage for {endpoint}")
        self.coverage[endpoint] = (rule, set(source_clocks), destination_clock)

    def check_vector(self, endpoint, inputs, expected):
        """Evaluate every combination of independent register and pad values in parallel."""
        source = self.wires[endpoint]
        require(self.leaves(source) == set(inputs), f"Unexpected pad cone at {endpoint}")
        mask = (1 << (1 << len(inputs))) - 1
        columns = {}
        for position, name in enumerate(inputs):
            span = 1 << position
            columns[name] = (mask // ((1 << (2 * span)) - 1)) * (((1 << span) - 1) << span)
        memo = dict(columns)

        def evaluate(pin):
            if pin in memo:
                return memo[pin]
            kind, args = self.nodes[pin]
            if kind == "CONST":
                return mask if args[0] == "VCC" else 0
            require(kind == "LUT", f"Unrecognized input {pin} at {endpoint}")
            drivers = [evaluate(driver) for driver in args[2:]]
            truth = int(args[1].split("'h")[1], 16)
            output = 0
            for index in range(1 << len(drivers)):
                if not (truth >> index) & 1:
                    continue
                term = mask
                for bit, signal in enumerate(drivers):
                    term &= signal if (index >> bit) & 1 else ~signal
                output |= term
            memo[pin] = output
            return output

        want = expected(columns) & mask
        actual = evaluate(source)
        require(actual == want, f"Pad truth mismatch at {endpoint}")
