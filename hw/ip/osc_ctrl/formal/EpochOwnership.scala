package deadhorse.osc_ctrl

import chisel3._
import chisel3.util.experimental.BoringUtils

/** Elapsed edges count upward and saturate at the captured demand. The runner
  * binds observedRemaining and observedActive to this DUT's actual registers
  * after flattening. All strengthening relations below are assertions.
  */
class StartupEdgeOwnership(fault: Boolean) extends RawModule {
  val clk = IO(Input(Clock()))
  val reset_n = IO(Input(Bool()))
  val clear = IO(Input(Bool()))
  val qualify = IO(Input(Bool()))
  val count = IO(Input(UInt(16.W)))
  val observedRemaining = IO(Input(UInt(16.W)))
  val observedActive = IO(Input(Bool()))
  val d = Module[OscStability](if (fault) new OscStability(qualifiedReset=true) {
    override protected def decrement(value: UInt): UInt = value - 2.U
  } else new OscStability(qualifiedReset=true))
  d.clk := clk
  d.reset_n := reset_n
  d.clear.get := clear
  d.qualify := qualify
  d.count := count
  d.oscillatorOn := true.B
  val request = BoringUtils.bore(d.request.out).asBool
  withClockAndReset(clk, (!reset_n).asAsyncReset) {
    val tracking = RegInit(false.B)
    val target = RegInit(0.U(16.W))
    val edges = RegInit(0.U(16.W))
    when(clear || !request) {
      tracking := false.B
      edges := 0.U
    }.elsewhen(!tracking) {
      target := Mux(count === 0.U, 1.U, count)
      tracking := true.B
      edges := 0.U
    }.elsewhen(edges < target) {
      edges := edges + 1.U
    }
    assert(tracking === observedActive)
    assert(!tracking || target =/= 0.U && edges <= target)
    assert(!tracking || edges === target || (observedRemaining +& edges) === target)
    assert(d.stable === (tracking && edges === target))
    cover(d.stable && target === 9.U)
    cover(d.stable && target === 1.U)
    cover(tracking && target === 65535.U && edges === 2.U)
  }
}

/** Source-local executor with arbitrary command data, ready/valid backpressure
  * and both early and late demands. Accepted commands retain ownership until
  * reply retirement or explicit cancellation. Closure uses the real gated
  * waveform from the project's functional ICG model.
  */
class ShutdownGateOwnership(fault: Boolean) extends RawModule {
  val clk = IO(Input(Clock()))
  val observe = IO(Input(Clock()))
  val reset_n = IO(Input(Bool()))
  val clear = IO(Input(Bool()))
  val request = IO(Input(Bool()))
  val verified = IO(Input(Bool()))
  val command = IO(Input(Bool()))
  val consume = IO(Input(Bool()))
  val localHold = IO(Input(Bool()))
  val coreIdle = IO(Input(Bool()))
  val d = Module[OscMainGate](if (fault) new OscMainGate(withClear=true) {
    override protected def gateEnable(value: Bool): Bool = value || this.localHold
  } else new OscMainGate(withClear=true))
  d.clk := clk
  d.reset_n := reset_n
  d.clear.get := clear
  d.request := request
  d.verified := verified
  d.command := command
  d.consume := consume
  d.localHold := localHold
  d.coreIdle := coreIdle
  val latched = withClockAndReset(clk, (!reset_n).asAsyncReset) {
    val pending = RegInit(false.B)
    val opening = RegInit(false.B)
    val closed = RegInit(false.B)
    val sawOpen = RegInit(false.B)
    val refused = RegInit(false.B)
    val previousBackpressure = RegInit(false.B)
    val previousResult = RegInit(false.B)
    val liveOpen = BoringUtils.bore(d.cell.en_i)
    val accepted = command && d.ready
    val retired = d.completed && consume
    assert(!accepted || !pending)
    assert(!d.completed || pending)
    assert(!d.completed || !d.result || !opening)
    assert(!previousBackpressure || clear || d.completed && d.result === previousResult)
    assert(!refused || clear || d.completed && !d.result)
    previousBackpressure := d.completed && !consume
    previousResult := d.result
    refused := accepted && !request && liveOpen && (localHold || !coreIdle)
    when(accepted) {
      pending := true.B
      opening := request
      when(request) { closed := false.B; sawOpen := true.B }
    }
    when(retired) { pending := false.B }
    when(d.completed && d.result) { closed := true.B }
    when(clear) {
      pending := false.B
      closed := false.B
      sawOpen := false.B
      refused := false.B
    }
    cover(sawOpen && closed)
    cover(refused && d.completed && !d.result)
    cover(previousBackpressure && retired)
    closed
  }
  withClockAndReset(observe, (!reset_n).asAsyncReset) {
    assert(!(latched || d.completed && d.result) || !d.gated.asBool)
  }
}

object EmitEpochOwnership extends App {
  val options = Array("--disable-all-randomization", "--disable-opt", "--strip-debug-info",
    "--verification-flavor=immediate", "--lower-to-core",
    "--ckg-name=prim_generic_clock_gating", "--ckg-input=clk_i", "--ckg-output=clk_o",
    "--ckg-enable=en_i", "--ckg-test-enable=test_en_i")
  for (fault <- Seq(false,true)) {
    val name = if (fault) "fault" else "correct"
    _root_.circt.stage.ChiselStage.emitSystemVerilogFile(
      chisel3.layer.elideBlocks(new StartupEdgeOwnership(fault)), Array("--target-dir", s"${args(0)}/startup-$name"), options)
    _root_.circt.stage.ChiselStage.emitSystemVerilogFile(
      chisel3.layer.elideBlocks(new ShutdownGateOwnership(fault)), Array("--target-dir", s"${args(0)}/shutdown-$name"), options)
  }
}
