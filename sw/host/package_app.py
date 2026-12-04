"""Package an SRAM-linked application for the production Deadhorse boot ROM."""
import argparse
import hashlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"dv/soc/boot"))
from image import bundle, flash


def number(s):
    return int(s,0)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bin",required=True,type=Path,help="flat initialized image linked at 0x20000000")
    p.add_argument("--output",required=True,type=Path,help="new flash file under build/")
    p.add_argument("--entry-offset",type=number,default=0,help="entry address minus 0x20000000")
    p.add_argument("--main-sram-kib",type=int,choices=(16,32),default=32,
                   help="16 for the production chip, 32 for the unified Nexys fixture (default)")
    p.add_argument("--allocation",type=number,help="RAM occupied by image, BSS, heap and stack; defaults to application window")
    p.add_argument("--lite",type=Path,help="optional RV32E binary at 0x30000000")
    p.add_argument("--start-lite",action="store_true")
    p.add_argument("--lite-data",type=number,default=0)
    p.add_argument("--lite-stack",type=number,default=256)
    p.add_argument("--config",type=Path,help="optional 4-byte-aligned configuration, at most 256 bytes")
    p.add_argument("--require-f",action="store_true",help="declare the F ISA extension for this application")
    p.add_argument("--layout",choices=("auto","slot-a","golden"),default="auto",
                   help="auto uses field slot A when it fits, otherwise the larger factory golden slot")
    p.add_argument("--full-image",action="store_true",help="include the logical directory's full erased tail")
    p.add_argument("--generation",type=number,help="field generation (default 1), or 0 for golden")
    args = p.parse_args()
    if args.start_lite and not args.lite:
        p.error("--start-lite requires an explicit --lite program")
    perf = args.bin.read_bytes()
    if perf.startswith(b"\x7fELF"):
        p.error("supply objcopy -O binary output; an ELF file contains additional headers")
    if not 0<=args.entry_offset<len(perf):
        p.error("entry offset must be inside initialized performance bytes")
    entry = args.entry_offset
    instruction_size = 4 if perf[entry]&3==3 else 2
    if entry%2 or entry+instruction_size>len(perf):
        p.error("entry must be halfword aligned and point to a complete initialized instruction")
    lite = args.lite.read_bytes() if args.lite else bytes.fromhex("73005010")
    if lite.startswith(b"\x7fELF"):
        p.error("--lite also requires objcopy -O binary output")
    config = args.config.read_bytes() if args.config else b""
    perf += bytes(-len(perf)%4)
    lite += bytes(-len(lite)%4)
    extent = 256+len(perf)+len(lite)+len(config)
    golden = args.layout=="golden" or (args.layout=="auto" and extent>20480)
    generation = args.generation if args.generation is not None else int(not golden)
    if golden and generation!=0:
        p.error("factory golden requires generation 0")
    if not golden and not 1<=generation<0xffffffff:
        p.error("slot A generation must be 1..0xfffffffe")
    slot,stride,capacity = (0,32768,131072) if golden else (1,20480,65536)
    if extent>stride:
        p.error(f"paired bundle occupies {extent} bytes; maximum slot extent is {stride}")
    try:
        allocation = args.allocation if args.allocation is not None else args.main_sram_kib * 1024 - 2048
        packed = bundle(perf,lite,config,main_sram_kib=args.main_sram_kib,allocation=allocation,entry=args.entry_offset,
                        generation=generation,start_lite=args.start_lite,lite_data=args.lite_data,
                        lite_stack=args.lite_stack,perf_isa=0x40001104 | (0x20 if args.require_f else 0))
    except ValueError as error:
        p.error(f"ABI3 rejected {error}")
    image = flash({slot:packed},stride=stride,capacity=capacity)
    if not args.full_image:
        if any(b!=0xff for b in image[65536:]):
            p.error("logical flash contains programmed bytes outside the physical backing")
        image = image[:65536]
    out = args.output.resolve()
    out.relative_to(ROOT/"build")
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open("xb") as f:
        f.write(image)
    name = "golden" if golden else "slot A"
    print(f"{out}: {len(image)} bytes, {name} extent {len(packed)}, SHA-256 {hashlib.sha256(image).hexdigest()}")


if __name__=="__main__":
    main()
