"""Supplement the GPL branch observer with two read-only, integer HPWL snapshots."""
import csv
import hashlib
import json
import os
from pathlib import Path
import struct

import gdb


output = Path(os.environ["PLAN06_NET_SAMPLES"])
requested = set(json.loads(os.environ["PLAN06_NET_ITERATIONS"]))
armed_iteration = None
UPDATE_ALL = "_ZN3gpl13NesterovPlace14updateNextIterEi"
UPDATE_REGION = "_ZN3gpl12NesterovBase14updateNextIterEi"


def net_memory(address, length):
    return bytes(gdb.selected_inferior().read_memory(address, length))


def net_symbol(name):
    return int(gdb.parse_and_eval("(unsigned long)&" + name))


def net_assert_bytes(address, code):
    if net_memory(address, len(code)) != code:
        raise ValueError("HPWL observation site differs from pinned compiler output")


def net_write(file, data):
    with (output / file).open("x") as f:
        print(json.dumps(data), file=f)


def db_identity(pointer):
    offset, name = struct.unpack("<I4xQ", net_memory(pointer, 16))
    # _dbObject::getOID(): the object offset is relative to the first object
    # after the page header. Derive the ID from its actual table, not an index.
    offset &= 0x7fffffff
    table, page_addr = struct.unpack("<QI4x", net_memory(pointer - offset - 16, 16))
    size, = struct.unpack("<I", net_memory(table + 28, 4))
    if not size or offset % size:
        raise ValueError("Invalid OpenDB object offset or table size")
    text = gdb.Value(name).cast(gdb.lookup_type("char").pointer()).string()
    return page_addr | (offset // size), text


def net_snapshot(iteration):
    common = gdb.parse_and_eval("((gpl::NesterovBase*)$rbx)->nbc_._M_ptr").dereference()
    vector = common["gNetStor_"]["_M_impl"]
    first, last = int(vector["_M_start"]), int(vector["_M_finish"])
    stride = int(gdb.lookup_type("gpl::GNet").sizeof)
    if first == 0 or not 0 < (last - first) // stride < 1000000 or (last-first) % stride:
        raise ValueError("Invalid native GNet vector")
    data = net_memory(first, last-first)
    total = 0
    seen = set()
    file = output / f"iter-{iteration}.tsv"
    with file.open("x", newline="") as f:
        writer = csv.writer(f, delimiter="\t", lineterminator="\n")
        writer.writerow(["dbnet_id", "net", "degree", "lx", "ly", "ux", "uy", "hpwl_dbu"])
        for offset in range(0, len(data), stride):
            pin_start, pin_end, _, nets, nets_end = struct.unpack_from("<5Q", data, offset)
            if nets_end-nets != 8 or pin_end < pin_start or (pin_end-pin_start)%8:
                raise ValueError("Ambiguous GPL net or pin list")
            gpl_net, = struct.unpack("<Q", net_memory(nets, 8))
            db_net, = struct.unpack("<Q", net_memory(gpl_net, 8))
            index, name = db_identity(db_net)
            if index in seen or index == 0 or not name:
                raise ValueError("Missing or duplicate OpenDB net identity")
            seen.add(index)
            lx, ly, ux, uy = struct.unpack_from("<4i", data, offset+48)
            degree = (pin_end-pin_start)//8
            if degree and (ux < lx or uy < ly):
                raise ValueError("Invalid nonempty net bounds")
            hpwl = 0 if ux < lx else (ux-lx) + (uy-ly)
            total += hpwl
            writer.writerow([index, name, degree, lx, ly, ux, uy, hpwl])
    native = int(gdb.parse_and_eval("(long long)$rcx"))
    if total != native:
        raise ValueError(f"Native HPWL {native} differs from per-net sum {total}")
    net_write(f"iter-{iteration}.json", dict(iteration=iteration, nets=len(seen), native_dbu=native,
              sum_dbu=total, sha256=hashlib.sha256(file.read_bytes()).hexdigest()))


class NetStop(gdb.Breakpoint):
    def __init__(self, address, kind):
        super().__init__(f"*{address:#x}", type=gdb.BP_HARDWARE_BREAKPOINT, internal=True)
        self.kind = kind

    def stop(self):
        global armed_iteration
        try:
            if self.kind == "iteration":
                current = int(gdb.parse_and_eval("(int)$esi"))
                if current in requested:
                    if armed_iteration is not None:
                        raise ValueError("Previous requested iteration missed the HPWL reduction")
                    armed_iteration = current
                    result_breakpoint.enabled = True
            else:
                stored = int(gdb.parse_and_eval("*(int*)($rbp-0xd4)"))
                if armed_iteration is None or stored != armed_iteration:
                    raise ValueError("Different native iteration at reduction")
                net_snapshot(stored)
                armed_iteration = None
                self.enabled = False
        except Exception as exc:
            net_write("error.json", dict(detail=str(exc), iteration=armed_iteration))
            return True
        return False


def net_install(event):
    global result_breakpoint, iteration_breakpoint
    if event.new_objfile.filename != os.environ["PLAN06_TYPES_FILE"]:
        return
    try:
        layout = {"gpl::NesterovBase": {"nbc_._M_ptr":40}, "gpl::NesterovBaseCommon":{"gNetStor_":72},
                  "gpl::GNet":{"gPins_":0,"nets_":24,"lx_":48,"ly_":52,"ux_":56,"uy_":60},
                  "gpl::Net":{"net_":0}, "odb::_dbObject":{"oid_":0},
                  "odb::dbObjectPage":{"table_":0,"page_addr_":8}, "odb::dbObjectTable":{"obj_size_":28}}
        for cls, fields in layout.items():
            for field, expected in fields.items():
                if int(gdb.parse_and_eval(f"(unsigned long)&(({cls}*)0)->{field}")) != expected:
                    raise ValueError("Debug field layout mismatch " + cls + "." + field)
        if gdb.lookup_type("odb::dbObjectPage").sizeof != 16:
            raise ValueError("Different OpenDB page header")
        name = net_symbol("_ZNK3odb5dbNet12getConstNameEv")
        net_assert_bytes(name + 4, bytes.fromhex("48 8b 47 08"))
        site = net_symbol(UPDATE_REGION) + 763
        # The fork_call computes the OpenMP sum. mov loads the completed int64
        # into rcx. The hardware breakpoint stops before its next store.
        net_assert_bytes(site-12, bytes.fromhex("e8 9c 75 cb fd 48 8b 8d 70 ff ff ff 48 89 8d 20 ff ff ff"))
        iteration = net_symbol(UPDATE_ALL) + 1
        net_assert_bytes(iteration-1, bytes.fromhex("55 48 89 e5"))
        result_breakpoint = NetStop(site, "result")
        result_breakpoint.enabled = False
        iteration_breakpoint = NetStop(iteration, "iteration")
        net_write("armed.json",dict(source="NesterovBase::updateNextIter after common getHpwl", offset=763,
                                    iterations=sorted(requested)))
    except Exception as exc:
        net_write("error.json",dict(detail=str(exc)))
        raise


gdb.events.new_objfile.connect(net_install)
