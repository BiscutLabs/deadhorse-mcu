"""Build a physical-board timing payload with the ordinary ABI3 directory."""
from pathlib import Path
import sys
import hashlib
import argparse
import json
import subprocess

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from io_measure import application, ROOT, CONTROL, PROFILES

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rx-after-start",action="store_true")
    parser.add_argument("--profile", choices=("fixed", "float"), default="fixed")
    parser.add_argument("--stream-frames", type=int, help="fixed-point CRC wire run, up to 600000 records")
    parser.add_argument("--queued-slow", action="store_true",
                        help="exercise the 2 KiB recorder queue and four modeled slow services in a stream run")
    parser.add_argument("--runtime-ram", action="store_true", help="test the 32 KiB FPGA and keep control history in its upper bank")
    parser.add_argument("--unified-sram", action="store_true", help="load and execute the contiguous 30 KiB FPGA application")
    args=parser.parse_args()
    if args.stream_frames is not None and (args.profile != "fixed" or not 6 <= args.stream_frames <= 600000):
        parser.error("stream capture requires fixed point and 6 to 600000 records")
    if args.queued_slow and not args.stream_frames:
        parser.error("--queued-slow requires --stream-frames")
    if args.runtime_ram and not args.stream_frames:
        parser.error("--runtime-ram requires --stream-frames")
    if args.unified_sram and (not args.queued_slow or not args.rx_after_start or args.runtime_ram):
        parser.error("--unified-sram requires --queued-slow --rx-after-start and a unified FPGA ROM")
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=True)
    app = out / "board-app"
    defines = ["BOARD_OBSERVE"]
    frames = args.stream_frames or 6
    if args.stream_frames:
        defines.extend(("BOARD_STREAM", f"FRAME_COUNT={frames}"))
    if args.rx_after_start:
        defines.append("ARM_AFTER_START")
    if args.queued_slow:
        defines.extend(("F01_QUEUE_RECORDER", "RESERVE_SLOW_WORK"))
    if args.runtime_ram:
        defines.append("F01_RUNTIME_RAM")
    if args.unified_sram:
        defines.append("F01_UNIFIED_SRAM")
    symbols = application(app, args.profile, "per-request", defines)
    image = (app / "slot-a.flash").read_bytes()
    (out / "bench-nor.hex").write_text("".join(image[i:i+4].hex()+"\n" for i in range(0,len(image),4)))
    # Native replay of the historical control workload on the identical six inputs.
    exe = app / "reference"
    subprocess.run(["gcc", "-Os", "-ffp-contract=off", *PROFILES[args.profile], f"-DFRAME_COUNT={frames}",
                    "-I"+str(app), "-I"+str(CONTROL/"src"),
                    HERE/"reference.c", CONTROL/"src/control_step.c", CONTROL/"src/control_init.c",
                    "-o", exe], check=True)
    trace = app / "native-control.u32le"
    replay = [exe, trace] if args.stream_frames else [exe]
    result=dict(profile=args.profile, rx_after_start=args.rx_after_start, allocation=symbols["__app_used"],
                sha256=hashlib.sha256(image).hexdigest(),
                digest=int(subprocess.check_output(replay, text=True).strip()))
    if args.stream_frames:
        result["stream_frames"] = frames
        result["native_trace_sha256"] = hashlib.sha256(trace.read_bytes()).hexdigest()
    if args.queued_slow:
        result.update(recorder_queue_bytes=2048, staging_bytes=256, modeled_slow_cycles_per_release=650)
    if args.runtime_ram:
        result.update(main_sram_bytes=32768, runtime_base=0x20004000, runtime_bytes=16384)
    if args.unified_sram:
        if not (symbols["upper_challenge"] == 0x20004008 and symbols["cross_record"] == 0x20003ff8
                and symbols["imu_bytes"] == 0x20007010 and symbols["log_pages"] >= 0x20004000
                and len((app/"app.bin").read_bytes()) > 16384):
            raise ValueError("wrong unified memory test placement")
        result.update(unified_sram=True, sram_layout="unified", main_sram_bytes=32768, application_bytes=30720,
                      app_payload_bytes=(app/"app.bin").stat().st_size, upper_pc=symbols["upper_challenge"],
                      recorder_queue_address=symbols["log_pages"], spi_rx_address=symbols["imu_bytes"])
    (app / "expected.json").write_text(json.dumps(result,indent=2)+"\n")
    print(result)
