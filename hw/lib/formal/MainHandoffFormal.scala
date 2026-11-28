package deadhorse.lib

import chisel3._
import circt.stage.ChiselStage
import deadhorse.top.SocResetDomains

private class MissingHandoffClear extends SocResetDomains {
  override def mainHandoff(parent: Bool): Bool =
    withClock((!mainClock.asBool).asClock) { RegNext(true.B) }
}

/** Compare the old and new consumer pipelines at stable observations. An
  * arbitrary choice while low determines whether to pass the next high pulse.
  * The chip's low-transparent ICG is separately checked at its actual pins.
  */
class MainHandoffFormal(variant: String) extends RawModule {
  val observe = IO(Input(Clock()))
  val reset_n = IO(Input(Bool()))
  val phase = IO(Input(Bool()))
  val aon = IO(Input(Clock()))
  val keepNext = IO(Input(Bool()))
  val warm = IO(Input(Bool()))
  val permit = IO(Input(Bool()))
  val d: SocResetDomains = Module(if (variant=="missingClear") new MissingHandoffClear else new SocResetDomains)
  d.mainClock := phase.asClock
  d.aonClock := aon
  d.sourceClock := phase.asClock
  d.scanClock := phase.asClock
  d.cold_n := reset_n
  d.warm_n := warm
  d.pin_n := true.B
  d.aonQualified := true.B
  d.mainQualified := permit
  val gate = withClockAndReset((!phase).asClock, (!reset_n).asAsyncReset) {
    RegNext(keepNext, false.B)
  }
  val gated = (phase && gate).asClock
  val pairs = Seq((d.released.coldMain,d.released.coldMainHandoff),
                  (d.released.warmMain,d.released.warmMainHandoff))
  for (((parent,hand),i) <- pairs.zipWithIndex) {
    val reference = ResetDistribution(gated,parent,s"reference$i")
    val candidate = Module(new ResetDistribution(if (variant == "corrupt" && i == 0) 3 else 2))
    candidate.clk := gated
    candidate.parent_n := hand
    withClockAndReset(observe, (!reset_n).asAsyncReset) {
      if (variant == "cover") { cover(candidate.released) }
      else { assert(reference === candidate.released) }
    }
  }
}

object EmitMainHandoffFormal extends App {
  for (variant <- Seq("correct","corrupt","cover","missingClear")) {
    ChiselStage.emitSystemVerilogFile(chisel3.layer.elideBlocks(new MainHandoffFormal(variant)),
      Array("--target-dir",s"${args(0)}/$variant"),
      Array("--disable-all-randomization","--verification-flavor=immediate","--lower-to-core","-strip-debug-info"))
  }
}
