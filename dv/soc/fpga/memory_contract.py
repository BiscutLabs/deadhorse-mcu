"""Exercise the approved reset/write outcomes on the digital SRAM bank interface."""
import argparse
from pathlib import Path
import subprocess

ROOT = Path.cwd()


def check(emit, output, depth, top, fault):
    width = (depth - 1).bit_length()
    # The owner chooses completion or cancellation. A fault changes only the
    # stimulus at the bank pins; the independent expected contents never change.
    injection = {
        "none": "",
        "wrong-row": "addr = target - 1;",
        "torn-word": "mask = 1;",
        "inhibit-bypass": "",
    }[fault]
    bench = output / f"bank-{depth}-{fault}.sv"
    bench.write_text(f"""
module bench;
  bit clk, en, wr, permit;
  bit [{width-1}:0] addr;
  bit [3:0] mask;
  bit [31:0] data;
  wire [31:0] q;
  wire bank_permit = {"1'b1" if fault == "inhibit-bypass" else "permit"};
  {top} dut (.clk(clk),.fpgaWritePermit(bank_permit),.port_enable(en),.port_write(wr),.port_address(addr),
             .port_data(data),.port_mask(mask),.port_result(q));
  reg [31:0] before_words [0:{depth-1}];
  reg [31:0] new_word, old_word, lane_bits;
  integer target;
  task tick;
    #5 clk=1; #5 clk=0;
  endtask
  initial begin
    for (integer mode=0; mode<2; mode++) begin
      for (integer m=0; m<16; m++) begin
        for (integer i=0; i<{depth}; i++) begin
          permit=1; en=1; wr=1; mask=15; addr=i;
          data=32'h13579bdf ^ (32'h01010207*i);
          before_words[i]=data; tick();
        end
        target=(m==0 ? {depth-1} : (m*67+3)%{depth});
        data=~before_words[target]; mask=m;
        lane_bits=0;
        for (integer b=0; b<4; b++) lane_bits[8*b +: 8]= {{8{{mask[b]}}}};
        old_word=before_words[target];
        new_word=(old_word & ~lane_bits) | (data & lane_bits);
        // Idle at the falling edge, then valid before the next rising edge.
        // A permissible late write must still be accepted.
        en=0; wr=0; #2; addr=target; wr=1; en=1; permit=(mode==1);
        if (mode==1 && m==15) begin {injection} end
        #3 clk=1; #5 clk=0;
        permit=1;
        for (integer i=0; i<{depth}; i++) begin
          addr=i; en=1; wr=0; tick();
          if (i!=target && q!==before_words[i]) $fatal(1,"WRONG_ROW %0d",i);
          if (i==target && q!==old_word && q!==new_word) $fatal(1,"TORN_WORD %0d",i);
          if (i==target && mode==0 && q!==old_word) $fatal(1,"CANCEL_FAILED %0d",i);
          if (i==target && mode==1 && q!==new_word) $fatal(1,"LEGAL_WRITE_LOST %0d",i);
        end
      end
    end
    $display("PASS bank %0d all rows, all masks, late write, completed and canceled", {depth});
  end
endmodule
""")
    sim = bench.with_suffix(".vvp")
    subprocess.run(["iverilog", "-g2012", "-s", "bench", "-o", sim, bench,
                    emit / (top + ".sv"), emit / f"memory_{depth}x32.sv"], check=True)
    result = subprocess.run(["vvp", sim], capture_output=True, text=True)
    transcript = result.stdout + result.stderr
    (bench.with_suffix(".log")).write_text(transcript)
    if fault == "none":
        result.check_returncode()
        if "PASS bank" not in transcript:
            raise ValueError(transcript)
    else:
        marker = {"wrong-row": "WRONG_ROW", "torn-word": "TORN_WORD",
                  "inhibit-bypass": "CANCEL_FAILED"}[fault]
        if not result.returncode or marker not in transcript:
            raise ValueError(f"Missing {marker}: {transcript}")
    print(transcript.splitlines()[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--emit", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--main-sram-kib", type=int, choices=(16, 32), default=16)
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    main_banks = args.main_sram_kib // 4  # 1,024 32-bit words per bank
    for depth, bank in ((1024, "SramWordBank"), (512, f"SramWordBank_{main_banks}")):
        for fault in ("none", "wrong-row", "torn-word", "inhibit-bypass"):
            check(args.emit, out, depth, bank, fault)


if __name__ == "__main__":
    main()
