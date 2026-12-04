package deadhorse.flight

import chisel3._
import chisel3.util.Cat
import chisel3.util.experimental.loadMemoryFromFileInline
import _root_.circt.stage.ChiselStage

/** Read-only SPI peripheral outside the FPGA chip boundary. */
class BenchNor(reloadable: Boolean = false) extends RawModule {
  val clk = IO(Input(Clock()))
  val cs = IO(Input(Bool()))
  val csDisabled = IO(Input(Bool()))
  val sclk = IO(Input(Bool()))
  val mosi = IO(Input(Bool()))
  val externalDq1 = IO(Input(Bool()))
  val miso = IO(Output(Bool()))
  // A second raw-clock BRAM port belongs to the external bench only.
  // SPI words use wire byte order (first byte in bits 31:24).
  val host = if (reloadable) Some(IO(new Bundle {
    val address = Input(UInt(14.W))
    val write = Input(Bool())
    val data = Input(UInt(32.W))
    val read = Output(UInt(32.W))
  })) else None
  val idle = cs || csDisabled
  withClockAndReset(clk, idle) {
    val previous = RegNext(sclk, false.B)
    val bits = RegInit(0.U(7.W))
    val header = RegInit(0.U(32.W))
    when(!previous && sclk) {
      when(bits < 32.U) { header := Cat(header(30,0), mosi) }
      when(bits < 64.U) { bits := bits + 1.U }
    }
    val rom = SyncReadMem(16384, UInt(32.W))
    host match {
      case Some(port) => port.read := rom.readWrite(port.address, port.data, true.B, port.write)
      case None => loadMemoryFromFileInline(rom, "bench-nor.hex")
    }
    val word = rom.read(header(15,2))
    val read = header(31,24) === 3.U && header(23,16) === 0.U && header(1,0) === 0.U
    val status = bits >= 8.U && header(7,0) === 5.U
    val statusMode = RegInit(false.B)
    when(bits === 8.U) { statusMode := status }
    val dataBit = word(~bits(4,0))
    miso := Mux(idle, externalDq1,
      Mux(statusMode, false.B, Mux(read && bits >= 32.U && bits < 64.U, dataBit, true.B)))
  }
}

object EmitBenchNor extends App {
  require(args.length == 1)
  ChiselStage.emitSystemVerilogFile(new BenchNor, Array("--target-dir", args(0)),
    Array("--disable-all-randomization", "--strip-debug-info"))
}
