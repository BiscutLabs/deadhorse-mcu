package deadhorse.top

import chisel3._
import chisel3.util.experimental.BoringUtils
import _root_.circt.stage.ChiselStage

/** Observe the actual main-memory write edge without injecting a bus master. */
class FlightIoProbe(rom: String, unifiedSram: Boolean=false) extends SocOscFlight(rom,unifiedSram) {
  private val port = digital.memory.dma.get
  val dmaWrite = IO(Output(Bool()))
  val dmaAddress = IO(Output(UInt(32.W)))
  val dmaMask = IO(Output(UInt(4.W)))
  val dmaData = IO(Output(UInt(32.W)))
  dmaWrite := BoringUtils.bore(port.req) && BoringUtils.bore(port.gnt) && BoringUtils.bore(port.bits.we)
  dmaAddress := BoringUtils.bore(port.bits.addr)
  dmaMask := BoringUtils.bore(port.bits.be)
  dmaData := BoringUtils.bore(port.bits.wdata)
}

object EmitFlightIoProbe extends App {
  require(args.length == 2 || args.length == 3 && args(2) == "--unified-32")
  ChiselStage.emitSystemVerilogFile(new FlightIoProbe(args(1),args.length == 3),
    Array("--target-dir", args(0)), Array("--disable-all-randomization",
      "--strip-debug-info", "--preserve-values=named", "--verification-flavor=immediate",
      "--lower-to-core", "--ckg-name=prim_generic_clock_gating",
      "--ckg-input=clk_i", "--ckg-output=clk_o", "--ckg-enable=en_i", "--ckg-test-enable=test_en_i"))
}
