"""GDB batch script for the authenticated OpenROAD x86-64 ELF."""
import json
import os
from pathlib import Path

import gdb


DIVERGENCE = "_ZN3gpl12NesterovBase15checkDivergenceEv"
UPDATE = "_ZN3gpl13NesterovPlace14updateNextIterEi"
CONVERGENCE = "_ZN3gpl12NesterovBase16checkConvergenceEiiPNS_9RouteBaseE"
trace_path = Path(os.environ["PLAN06_TRACE_FILE"])
last_iteration = None
exit_code = None
error = None


def record(event, **fields):
    with trace_path.open("a") as handle:
        handle.write(json.dumps(dict(event=event, **fields)) + "\n")


def run(command):
    return gdb.execute(command, to_string=True)


def addr(symbol):
    return int(gdb.parse_and_eval("(unsigned long)&" + symbol))


def assert_code(addr, expected):
    observed = bytes(gdb.selected_inferior().read_memory(addr, len(expected)))
    if expected != observed:
        raise ValueError(f"Unexpected instruction at {addr:#x}")


class Sample(gdb.Breakpoint):
    def __init__(self, event, address):
        super().__init__(f"*{address:#x}", type=gdb.BP_HARDWARE_BREAKPOINT, internal=True)
        self.event = event

    def stop(self):
        global last_iteration, error
        try:
            if self.event == "iteration":
                last_iteration = int(gdb.parse_and_eval("(int)$esi"))
                return False
            reg = "$rdi" if self.event == "GPL-0323" else "$r14"
            obj = gdb.parse_and_eval(f"(gpl::NesterovBase *){reg}").dereference()
            group = obj["pb_"]["_M_ptr"].dereference()["group_"]
            name = "Top-level"
            if int(group):
                db = group.cast(gdb.lookup_type("odb::_dbGroup").pointer())
                name = db.dereference()["name_"].string()
            if last_iteration is None:
                raise ValueError("Region event before iteration update")
            record(self.event, iteration=last_iteration, region=name,
                   overflow=float(obj["sum_overflow_unscaled_"]),
                   min_overflow=float(obj["minSumOverflow_"]),
                   hpwl_dbu=int(obj["prev_hpwl_"]),
                   hpwl_at_min_overflow_dbu=float(obj["hpwlWithMinSumOverflow_"]))
        except Exception as exc:
            error = str(exc)
            return True
        return False


def exited(event):
    global exit_code
    exit_code = event.exit_code if hasattr(event, "exit_code") else None


def main():
    run("set pagination off")
    run("set confirm off")
    run("set language c++")
    run("set startup-with-shell off")
    run("set disable-randomization off")
    run("set print thread-events off")
    # Let the original Nix wrapper establish its environment before its exec.
    run("catch exec")
    run("run")
    if Path(gdb.current_progspace().filename) != Path(os.environ["PLAN06_EXPECT_ELF"]):
        raise ValueError("Wrapper did not exec the pinned OpenROAD binary")
    run("delete breakpoints")
    run('add-symbol-file "' + os.environ["PLAN06_TYPES_FILE"] + '" 0')
    # These offsets independently match the real compiler's loads, not assumptions
    # about struct layout. Actual sample reads use the source-derived type fields.
    layout = {"gpl::NesterovBase": {"pb_._M_ptr": 0x18, "sum_overflow_unscaled_": 0x3b4,
                                  "prev_hpwl_": 0x3c0, "minSumOverflow_": 0x3e0,
                                  "hpwlWithMinSumOverflow_": 0x3e4},
              "gpl::PlacerBase": {"group_": 0x110}, "odb::_dbGroup": {"name_": 0x8}}
    for cls, fields in layout.items():
        for field, expected in fields.items():
            lookup = f"(unsigned long)&(({cls} *)0)->{field}"
            if int(gdb.parse_and_eval(lookup)) != expected:
                raise ValueError("Debug type layout mismatch: " + lookup)
    site = addr(DIVERGENCE) + 0x6a
    # This is the first instruction reached only after all three 0323 tests pass.
    # The immediately preceding conditional jump skips the original warning block.
    assert_code(site-6, bytes.fromhex("0f 86 9c 00 00 00 c6 87 d0 03 00 00 01"))
    Sample("iteration", addr(UPDATE))
    Sample("GPL-0323", site)
    if os.environ["PLAN06_TRACE_COMPLETION"] == "1":
        entry = addr(CONVERGENCE) + 0x6b
        assert_code(entry, bytes.fromhex("4c 89 a5 68 ff ff ff 49 8b 46 18"))
        Sample("converged", entry)
    gdb.events.exited.connect(exited)
    record("armed", source="NesterovBase::checkDivergence", offset="0x6a",
           sampled_at="isDiverged_ = true", units="DBU")
    run("continue")
    if error or exit_code is None:
        raise ValueError(error or "Inferior did not exit normally")
    record("exit", code=exit_code)
    gdb.execute("quit " + str(exit_code))


try:
    main()
except Exception as exc:
    record("observer_error", detail=str(exc))
    gdb.execute("quit 125")
