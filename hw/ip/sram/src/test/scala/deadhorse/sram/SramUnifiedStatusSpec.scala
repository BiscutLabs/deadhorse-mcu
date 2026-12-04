package deadhorse.sram

import chisel3._
import chisel3.util._
import chisel3.simulator.ChiselSim
import chisel3.testing.HasTestingDirectory
import java.nio.file.Paths
import org.scalatest.funsuite.AnyFunSuite

/** Two independent synchronous memories respond to the owner's public test ports. */
class SramUnifiedStatusBench extends RawModule {
  val clk=IO(Input(Clock())); val aonClock=IO(Input(Clock()))
  val cold_n=IO(Input(Bool())); val start=IO(Input(Bool())); val inject=IO(Input(Bool()))
  val done=IO(Output(Bool())); val failed=IO(Output(Bool()))
  val failAddress=IO(Output(UInt(32.W))); val result=IO(Output(new MarchResult(13)))
  val owner=Module(new SramBist(mainWords=8192,aonWords=8))
  owner.clk:=clk; owner.aonClock:=aonClock; owner.cold_n:=cold_n; owner.epoch_n:=cold_n
  owner.start:=start; owner.keyed:=true.B; owner.authorized:=true.B
  owner.mainReset_n:=false.B; owner.aonReset_n:=false.B
  done:=owner.done; failed:=owner.failed; failAddress:=owner.failAddress; result:=owner.result

  def memory(port: SramPort, clock: Clock, words: Int, injectLast: Bool): Unit = withClock(clock) {
    val ram=SyncReadMem(words,UInt(32.W))
    val address=port.address(log2Ceil(words)-1,0)
    val read=port.enable && !port.write
    when(port.enable && port.write) { ram.write(address,port.data) }
    val data=ram.read(address,read)
    val corrupt=RegEnable(injectLast && address===(words-1).U,read)
    // The fault occurs on a read of all ones, allowing both data fields to be checked.
    port.result:=Mux(corrupt && data.andR,data ^ "h01000000".U,data)
  }
  memory(owner.main,clk,8192,inject)
  memory(owner.aon,aonClock,8,false.B)
}

class SramUnifiedStatusSpec extends AnyFunSuite with ChiselSim {
  implicit val outputDirectory: HasTestingDirectory=new HasTestingDirectory {
    def getDirectory=Paths.get("build/t35/unified-status").toAbsolutePath
  }
  test("the combined BIST preserves the highest failing word, byte address, data and March phase") {
    simulateRaw(new SramUnifiedStatusBench) { d =>
      def both(n: Int): Unit=for(_<-0 until n) { d.clk.step(); d.aonClock.step() }
      for(fault<-Seq(false,true)) {
        d.cold_n.poke(false.B); d.start.poke(false.B); d.inject.poke(fault.B); both(4)
        d.cold_n.poke(true.B); both(24)
        d.start.poke(true.B); both(1); d.start.poke(false.B); both(16)
        // Let the short AON March return through the real FIFO, then let the
        // full main March finish and both owners relinquish their ports.
        d.aonClock.step(200); d.clk.step(20*8192+16); both(24)
        d.done.expect(true.B)
        d.failed.expect(fault.B); d.result.failed.expect(fault.B)
        if(fault) {
          d.result.address.expect(8191.U,"BIST_HIGH_WORD")
          d.failAddress.expect("h20007ffc".U)
          d.result.expected.expect("hffffffff".U)
          d.result.observed.expect("hfeffffff".U)
          d.result.phase.expect(2.U)
        } else d.failAddress.expect(0.U)
      }
    }
  }
}
