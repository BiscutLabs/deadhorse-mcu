package deadhorse.lib

import chisel3._
import chisel3.util._
import deadhorse.watchdog.WatchdogChannel
import deadhorse.osc_ctrl.ResetBootstrap
import deadhorse.top.SocResetSlot
import _root_.circt.stage.ChiselStage

/** Compare the actual new hold output with the former decoded output.
  * All settings, commands, pause and both reset inputs remain arbitrary. */
class WatchdogResetSourceFormal(variant: String, paused: Boolean) extends RawModule {
  val clk=IO(Input(Clock()));val por_n=IO(Input(Bool()));val reset_n=IO(Input(Bool()))
  val period=IO(Input(UInt(32.W)));val window=IO(Input(UInt(32.W)));val warning=IO(Input(UInt(32.W)))
  val start=IO(Input(Bool()));val feed=IO(Input(Bool()));val pause=IO(Input(Bool()))
  val d=Module(new WatchdogChannel(paused) {
    override protected def holdOutput(registered: Bool, decoded: Bool): Bool={
      val actual=if(variant=="corrupt") RegNext(registered,false.B) else registered
      if(variant=="cover") {cover(actual);cover(cause && !actual)}
      else {assert(actual===decoded)}
      actual
    }
  })
  d.clk:=clk;d.por_n:=por_n;d.reset_n:=reset_n;d.period:=period;d.window:=window;d.warning:=warning
  d.start:=start;d.feed:=feed;d.pause.foreach(_:=pause)
}

/** Predicate invariant over an arbitrary selected-clock edge stream. All
  * compared production state has that same clock. Replacing the mux output's
  * edge stream does not restrict its state transitions; this is not a proof of
  * the clock mux, elapsed time or phase relationships. Reset inputs stay free. */
class BootstrapResetSourceFormal(variant: String, qualified: Boolean) extends RawModule {
  val selectedClock=IO(Input(Clock()))
  val pin_n=IO(Input(Bool()));val por_n=IO(Input(Bool()))
  val select=IO(Input(Bool()));val bypass=IO(Input(Bool()))
  val cold_n=IO(Input(Bool()));val released_n=IO(Input(Bool()))
  val d=Module(new ResetBootstrap(qualifiedResets=qualified) {
    override protected def stableOutput(registered: Bool, decoded: Bool): Bool={
      val actual=if(variant=="corrupt") RegNext(registered,false.B) else registered
      if(variant=="cover") {cover(actual)} else {assert(actual===decoded)}
      actual
    }
  })
  d.rcClock:=selectedClock;d.externalAonClock:=selectedClock;d.externalReset_n:=pin_n;d.supplyReset_n:=por_n
  d.selectExternal:=select;d.bypassPor:=bypass
  d.releases.foreach {r=>r.cold:=cold_n;r.pin:=released_n}
}

/** Production USB slot composition: both raw USB predicates are the same
  * cohort. Preserve the generic slot's independent-reset contract elsewhere. */
class UsbSlotResetSourceFormal(variant: String) extends RawModule {
  val clk=IO(Input(Clock()));val reset_n=IO(Input(Bool()))
  val bus=IO(new LocalBus);val target=IO(Flipped(new LocalBus))
  val release=Module(new ResetRelease);release.clk:=clk;release.reset_n:=reset_n
  val endpoint=Module(new ResetRelease);endpoint.clk:=clk;endpoint.reset_n:=reset_n
  val old=Module(new SocResetSlot);val now=Module(new SocResetSlot)
  for(d<-Seq(old,now)) {
    d.clk:=clk;d.reset_n:=release.released;d.endpointReady:=endpoint.released
    d.bus.req:=bus.req;d.bus.bits:=bus.bits
    d.target.gnt:=target.gnt;d.target.rvalid:=target.rvalid;d.target.rdata:=target.rdata;d.target.err:=target.err
  }
  old.endpointReset_n:=reset_n
  now.endpointReset_n:=(if(variant=="corrupt") false.B else release.released)
  bus.gnt:=now.bus.gnt;bus.rvalid:=now.bus.rvalid;bus.rdata:=now.bus.rdata;bus.err:=now.bus.err
  target.req:=now.target.req;target.bits:=now.target.bits
  withClockAndReset(clk,(!reset_n).asAsyncReset) {
    if(variant=="cover") {cover(now.bus.gnt);cover(now.bus.rvalid)}
    else {
      assert(release.released===endpoint.released)
      assert(old.bus.gnt===now.bus.gnt);assert(old.bus.rvalid===now.bus.rvalid)
      assert(old.bus.rdata===now.bus.rdata);assert(old.bus.err===now.bus.err)
      assert(old.target.req===now.target.req)
      // Existing packet storage is intentionally undefined until first grant.
      when(old.target.req || now.target.req) {assert(old.target.bits.asUInt===now.target.bits.asUInt)}
      assert(old.quiescent===now.quiescent)
    }
  }
}

object EmitResetSourceFormal extends App {
  require(args.length==2)
  for(v<-Seq("correct","corrupt","cover")) {
    val gen=()=> args(0) match {
      case "watchdog"=>new WatchdogResetSourceFormal(v,false)
      case "watchdog-paused"=>new WatchdogResetSourceFormal(v,true)
      case "bootstrap"=>new BootstrapResetSourceFormal(v,false)
      case "bootstrap-qualified"=>new BootstrapResetSourceFormal(v,true)
      case "usb-slot"=>new UsbSlotResetSourceFormal(v)
    }
    ChiselStage.emitSystemVerilogFile(chisel3.layer.elideBlocks(gen()),
      Array("--target-dir",s"${args(1)}/$v"),Array("--disable-all-randomization",
        "--verification-flavor=immediate","--lower-to-core","--strip-debug-info"))
  }
}
