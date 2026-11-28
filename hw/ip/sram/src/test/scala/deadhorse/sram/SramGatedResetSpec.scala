package deadhorse.sram

import deadhorse.lib.RegisterInitializationSeed.{settings => registerSeedSettings}

import chisel3._
import chisel3.util._
import chisel3.simulator.{ChiselSim,Settings}
import chisel3.testing.HasTestingDirectory
import deadhorse.lib._
import java.nio.file.Paths
import org.scalatest.funsuite.AnyFunSuite

/** Production clock ancestry: shared fence on ungated main, BIST behind ICG. */
class SramGatedResetBench(fault: Boolean=false) extends RawModule {
  val root=IO(Input(Clock()));val aon=IO(Input(Clock()));val gate=IO(Input(Bool()))
  val cold=IO(Input(Bool()));val pin=IO(Input(Bool()))
  val request=IO(Flipped(Decoupled(UInt(41.W))));val response=IO(Decoupled(UInt(34.W)))
  val held=IO(Output(Bool()));val mainWrite=IO(Output(Bool()));val aonWrite=IO(Output(Bool()))
  val sharedOpen=IO(Output(Bool()));val localOpen=IO(Output(Bool()))
  val icg=Module(new ClockGate(ClockGateTarget.Model));icg.clk_i:=root;icg.en_i:=gate;icg.test_en_i:=false.B
  val mr=Module(new ResetRelease);val ar=Module(new ResetRelease)
  mr.clk:=root;ar.clk:=aon;mr.reset_n:=cold;ar.reset_n:=cold
  val fence=Module(new CdcEpoch(rawCapture=true))
  fence.aClock:=root;fence.bClock:=aon;fence.aReset_n:=mr.released;fence.bReset_n:=ar.released
  fence.cancel_n:=cold && pin
  val mainUp=ResetDistribution(icg.clk_o,mr.released,"coldMainConsumers")
  val aonUp=ResetDistribution(aon,ar.released,"coldAonConsumers")
  val owner=Module(new SramBist(16,8,qualifiedResets=true,sharedPinFence=true) {
    override protected def localMainOpening(clock: Clock,parent: Bool): Bool=
      if(fault) parent else super.localMainOpening(clock,parent)
  })
  owner.clk:=icg.clk_o;owner.aonClock:=aon;owner.cold_n:=cold;owner.epoch_n:=pin
  owner.domainReset.get.main:=mainUp;owner.domainReset.get.aon:=aonUp
  owner.pinFence.get.main:=fence.aOpen;owner.pinFence.get.aon:=fence.bOpen
  owner.authorized:=true.B;owner.mainReset_n:=false.B;owner.aonReset_n:=false.B
  owner.main.result:=0.U;owner.aon.result:=0.U
  val port=Module(new SramDmi("build/t20/i1/sram/sram_regs.json"))
  port.clk:=icg.clk_o;port.reset_n:=mainUp;port.epoch_n:=owner.commandOpen;port.clear:=false.B
  port.request<>request;response<>port.response
  owner.start:=port.start;owner.keyed:=port.keyed
  port.busy:=owner.busy;port.done:=owner.done;port.failed:=owner.failed;port.rejected:=owner.rejected
  port.resetAck:=owner.resetAck;port.failAddress:=owner.failAddress;port.result:=owner.result
  held:=owner.resetHold;mainWrite:=owner.main.enable;aonWrite:=owner.aon.enable
  sharedOpen:=fence.aOpen;localOpen:=owner.commandOpen
}

class SramGatedResetSpec extends AnyFunSuite with ChiselSim {
  implicit val outputDirectory: HasTestingDirectory=new HasTestingDirectory {
    def getDirectory=Paths.get("build/t44/sram-gated-reset").toAbsolutePath
  }
  val settings=Settings.defaultRaw[SramGatedResetBench].withLibraryPaths(Seq(
    Paths.get("hw/vendor/ibex_ref/vendor/lowrisc_ip/ip/prim_generic/rtl/prim_generic_clock_gating.sv").toAbsolutePath.toString))
  val gates=Array("--ckg-name=prim_generic_clock_gating","--ckg-input=clk_i",
    "--ckg-output=clk_o","--ckg-enable=en_i","--ckg-test-enable=test_en_i")
  def check(pending: Boolean,fault: Boolean): Unit={
    simulateRaw(new SramGatedResetBench(fault),firtoolOpts=gates,settings=settings) {d=>
      def high(b: Bool)=b.peek().litToBoolean
      def step(n: Int=1): Unit=for(_<-0 until n) {d.root.step();d.aon.step()}
      d.gate.poke(true.B);d.cold.poke(false.B);d.pin.poke(false.B)
      d.request.valid.poke(false.B);d.request.bits.poke(0.U);d.response.ready.poke(false.B)
      step(4);d.cold.poke(true.B);d.pin.poke(true.B);step(20)
      d.sharedOpen.expect(true.B);d.localOpen.expect(true.B)
      d.request.bits.poke(((BigInt(0x70)<<34)|(BigInt(2)<<32)|BigInt("42535431",16)).U)
      d.request.valid.poke(true.B);d.request.ready.expect(true.B);step();d.request.valid.poke(false.B)
      if(!pending) {
        var n=0;while(!high(d.response.valid)&&n<32) {step();n+=1}
        assert(n<32,"GATED_BIST_DMI_REPLY");d.held.expect(true.B)
      }
      d.gate.poke(false.B);step(2) // gated consumer stops, root and AON continue
      d.pin.poke(false.B);d.held.expect(false.B);d.mainWrite.expect(false.B);d.aonWrite.expect(false.B)
      d.pin.poke(true.B);step(20)
      d.sharedOpen.expect(true.B)
      d.held.expect(false.B,"BIST_GATED_CANCEL_REPLAY")
      d.localOpen.expect(false.B,"BIST_GATED_CLEAR_NOT_CONSUMED")
      d.gate.poke(true.B)
      for(_<-0 until 24) {step();d.held.expect(false.B,"BIST_GATED_CANCEL_REPLAY");d.mainWrite.expect(false.B);d.aonWrite.expect(false.B)}
      d.localOpen.expect(true.B);d.response.valid.expect(true.B,"GATED_BIST_DMI_REPLY_LOST")
      d.response.bits.expect(0.U)
    }
  }
  for(pending<-Seq(false,true)) test(s"shared pin fence cannot replay a cancelled BIST with gated main, queued=$pending") {
    check(pending,false)
  }
  test("negative control rejects reopening without local cancellation consumption") {
    val error=intercept[chisel3.simulator.FailedExpectationException[_]] {check(true,true)}
    assert(error.getMessage.contains("BIST_GATED_CLEAR_NOT_CONSUMED"))
  }
}
