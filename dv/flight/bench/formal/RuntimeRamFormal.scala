package deadhorse.flight

import chisel3._
import chisel3.util._
import _root_.circt.stage.ChiselStage
import java.nio.file.Paths

class RuntimeRamFormal(fault: Boolean) extends RawModule {
  val clk = IO(Input(Clock()))
  val reset = IO(Input(Bool()))
  val req = IO(Input(Bool()))
  val gnt = IO(Input(Bool()))
  val addr = IO(Input(UInt(30.W)))
  val watch = IO(Input(UInt(12.W)))
  val mask = IO(Input(UInt(4.W)))
  val payload = IO(Input(UInt(32.W)))
  val write = IO(Input(Bool()))
  val otherError = IO(Input(Bool()))
  val otherData = IO(Input(UInt(32.W)))
  val ram = Module(new BenchRuntimeRam)
  withClockAndReset(clk, reset) {
    // One grant-free edge after an accepted request is sufficient for a
    // pending store. The production peripheral bus also waits for its reply.
    val previous = RegInit(false.B)
    ram.clk := clk
    ram.req := req && !reset
    ram.grant := gnt && !previous
    val take = ram.req && ram.grant
    previous := take
    ram.word := addr
    ram.write := write
    ram.lanes := mask
    ram.wdata := (if (fault) payload ^ 1.U else payload)
    ram.fabricData := otherData
    ram.fabricError := otherError

    val ready = RegNext(true.B, false.B)
    val watched = RegEnable(watch, !ready)
    val hit = addr >= (0x20004000L/4).U && addr < (0x20008000L/4).U
    val selected = RegEnable(hit, take)
    val writing = RegEnable(write, take)
    val watchedRead = RegNext(take && ready && hit && !write && addr(11,0) === watched, false.B)
    val known = RegInit(0.U(4.W))
    val value = Reg(Vec(4, UInt(8.W)))
    when(take && ready && hit && write && addr(11,0) === watched) {
      known := known | mask
      for (i <- 0 until 4) { when(mask(i)) { value(i) := payload(8*i+7,8*i) } }
    }
    when(previous) {
      assert(ram.error === (!selected && otherError))
      when(!selected) { assert(ram.data === otherData) }
      when(selected && writing) { assert(ram.data === 0.U) }
    }
    when(watchedRead) {
      for (i <- 0 until 4) { when(known(i)) { assert(ram.data(8*i+7,8*i) === value(i)) } }
    }
    cover(watchedRead && known.andR)
    cover(previous && !selected && otherError)
  }
}

object EmitRuntimeRamFormal extends App {
  for (mode <- Seq("normal", "corrupt")) {
    ChiselStage.emitSystemVerilogFile(chisel3.layer.elideBlocks(new RuntimeRamFormal(mode == "corrupt")),
      Array("--target-dir", Paths.get(args(0), mode).toString),
      Array("--disable-all-randomization", "--verification-flavor=immediate", "--strip-debug-info"))
  }
}
