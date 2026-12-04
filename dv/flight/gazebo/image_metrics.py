"""Summarize passive instrumentation of the stepped hover image."""
import csv
import json
from pathlib import Path
from statistics import median
import subprocess


def describe(values):
    return dict(min=min(values), median=median(values), max=max(values))


def benchmark(stream, symbols, app, frames):
    rows = [{k: int(v) for k, v in row.items()} for row in csv.DictReader(stream)]
    if len(rows) != len(frames) or any(r["seq"] != i for i,r in enumerate(rows)):
        raise ValueError("wrong number or order of measured frames")
    for r, frame in zip(rows, frames, strict=True):
        if (r["request_to_dma"] != frame["transfer_cycles"] or
                r["arrival_to_request"] + r["request_to_apply"] != r["arrival_to_apply"] or
                sum(r[k] for k in ("request_to_dma","dma_to_control","control_call","control_return_to_apply"))
                != r["request_to_apply"]):
            raise ValueError("timing regions do not reconcile")
    end = max(r["stack_peak_bytes"] for r in rows)
    syms = {k:int(v,16) for k,v in symbols.items()}
    stack = syms["__stack_top"] - syms["__stack_bottom"]
    memory = dict(payload_bytes=(app / "app.bin").stat().st_size,
                  bss_bytes=syms["__bss_end"]-syms["__bss_start"],
                  allocated_bytes=syms["__app_used"], stack_reserved_bytes=stack,
                  stack_observed_peak_bytes=end, observed_stack_margin_bytes=stack-end,
                  abi3_allocation_margin_bytes=30720-syms["__app_used"])
    section_table = subprocess.check_output(["riscv64-unknown-elf-size", "-A", app / "app.elf"], text=True)
    memory["elf_sections_bytes"] = {p[0]:int(p[1]) for line in section_table.splitlines()
                                    if len(p:=line.split())==3 and p[0] in (".text",".rodata",".data",".bss")}
    frames_static = {}
    for stack_file in sorted(app.glob("*.su")):
        for line in stack_file.read_text().splitlines():
            label, size, kind = line.split("\t")
            if kind == "static": frames_static[label.rsplit(":",1)[-1]] = int(size)
    memory["gcc_static_function_frames_bytes"] = frames_static
    if memory["abi3_allocation_margin_bytes"] < 0 or not 0 < end <= stack:
        raise ValueError("image exceeds its stack or SRAM reservation")
    cycles = {field:describe([r[field] for r in rows]) for field in rows[0]
              if field not in ("seq", "changed_lanes", "stack_peak_bytes") and not field.endswith("_ticks")}
    # Allow arrival immediately after an unfresh STATUS snapshot: finish that
    # poll and reserve one complete fresh-status period before the burst. This
    # is an estimate from sampled maxima, not a WCET proof.
    software = max(r["request_to_apply"]+r["apply_to_next_poll"] for r in rows)
    polling_reserve = 2*cycles["max_idle_poll"]["max"]
    observed = max(r["arrival_to_apply"]+r["apply_to_next_poll"] for r in rows)
    return dict(frames=len(rows), main_clock_hz=8_000_000, physical_pwm_hz=250,
                core_cycles=cycles, memory=memory,
                request_to_earliest_matching_pwm_rise_us=describe(
                    [r["request_to_first_matching_rise_ticks"]/96 for r in rows]),
                request_to_last_matching_pwm_fall_us=describe(
                    [r["request_to_all_widths_ticks"]/96 for r in rows]),
                records_with_changed_outputs=sum(r["changed_lanes"]>0 for r in rows),
                observed_sample_to_poll_resumption_max_cycles=observed,
                polling_phase_estimate_cycles=software+polling_reserve,
                time_left_cycles={k:dict(observed=v-observed, estimated_polling_phase=v-software-polling_reserve)
                                  for k,v in (("1000Hz",8000),("500Hz",16000))},
                scope="Stepped hover, no IRQ/RC/GPS/recorder load. The image busy-polls through spare time.")


def board_benchmark(capture):
    from audit_capture import check
    audit = check(capture)
    if audit["target"] != "fpga":
        raise ValueError("physical metrics require a complete verified J13 capture")
    stages = {"spi_cs_active_us": [], "spi_start_to_observed_last_fall_us": [],
              "spi_request_spacing_us": [], "pwm_period_us": []}
    previous = None
    for line in (capture / "trace.jsonl").read_bytes().splitlines():
        frame = json.loads(line)["board"]
        start = frame["spi_start_us"]
        stages["spi_cs_active_us"].append((frame["spi_end_us"]-start)&0xffffffff)
        fall = max(((t+w)-start)&0xffffffff for t,w in zip(frame["rise_us"],frame["width_us"],strict=True))
        stages["spi_start_to_observed_last_fall_us"].append(fall)
        stages["pwm_period_us"].extend(frame["period_us"])
        if previous is not None:
            stages["spi_request_spacing_us"].append((start-previous)&0xffffffff)
        previous=start
    return dict(target="fpga", frames=audit["frames"],
                trace_sha256=json.loads((capture / "result.json").read_bytes())["trace_sha256"],
                observed={name:describe(values) for name,values in stages.items() if values},
                scope="CS and completed pad waveforms in board time; polling observes a later valid "
                      "wave when several periods elapsed. This cannot time an internal SRAM write.")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Summarize verified J13 wire timing.")
    parser.add_argument("--board", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    products = Path(__file__).resolve().parents[3] / "build"
    for path in (args.board,args.output): path.resolve().relative_to(products)
    content = json.dumps(board_benchmark(args.board), indent=2)
    with args.output.open("x") as dest: dest.write(content+"\n")
    print(content)
