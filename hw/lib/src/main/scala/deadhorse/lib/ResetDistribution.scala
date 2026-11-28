package deadhorse.lib

import chisel3._

/** Same-domain release pipeline after the shared two-flop synchronizer.
  * Parent reset propagates assertion without a clock. Every added stage is
  * a real recovery/removal endpoint, never a synchronizer timing exception.
  */
class ResetDistribution(depth: Int = 2) extends RawModule {
  require(depth >= 1 && depth <= 4)
  val clk = IO(Input(Clock()))
  val parent_n = IO(Input(Bool()))
  val released = IO(Output(Bool()))
  var preceding = true.B
  for (i <- 0 until depth) {
    val stage = withClockAndReset(clk, (!parent_n).asAsyncReset) {
      val q = RegInit(false.B).suggestName(s"release_stage_$i")
      q := preceding
      dontTouch(q)
      q
    }
    preceding = stage
  }
  released := preceding
}

object ResetDistribution {
  def apply(clock: Clock, parent: Bool, name: String): Bool = {
    val d = Module(new ResetDistribution).suggestName(name)
    d.clk := clock; d.parent_n := parent
    d.released
  }
}
