package deadhorse.flight

import chisel3._
import chisel3.util._
import _root_.circt.stage.ChiselStage

/** FPGA-only CPU data bank on the registered, single-outstanding peripheral bus. */
class BenchRuntimeRam extends RawModule {
  val clk = IO(Input(Clock()))
  val req = IO(Input(Bool()))
  val grant = IO(Input(Bool()))
  val word = IO(Input(UInt(30.W)))
  val wdata = IO(Input(UInt(32.W)))
  val lanes = IO(Input(UInt(4.W)))
  val write = IO(Input(Bool()))
  val fabricError = IO(Input(Bool()))
  val fabricData = IO(Input(UInt(32.W)))
  val error = IO(Output(Bool()))
  val data = IO(Output(UInt(32.W)))

  withClock(clk) {
    val bank = SyncReadMem(4096, Vec(4, UInt(8.W)))
    val accepted = req && grant
    val upper = word(29,12) === (0x20004000L >> 14).U
    val selected = RegEnable(upper, accepted)
    val store = RegNext(accepted && upper && write)
    // All write pins are driven by main-clock registers without async reset.
    val row = RegNext(word(11,0))
    val bytes = RegNext(wdata).asTypeOf(Vec(4, UInt(8.W)))
    val enables = Reg(Vec(4, Bool()))
    enables := VecInit(lanes.asBools)
    val read = bank.readWrite(Mux(store, row, word(11,0)), bytes,
      enables, true.B, store).asUInt
    val stored = RegEnable(write, accepted)
    data := Mux(selected, Mux(stored, 0.U, read), fabricData)
    error := fabricError && !selected
  }
}

object EmitBenchRuntimeRam extends App {
  require(args.length == 1)
  ChiselStage.emitSystemVerilogFile(new BenchRuntimeRam, Array("--target-dir", args(0)),
    Array("--disable-all-randomization", "--strip-debug-info"))
}
