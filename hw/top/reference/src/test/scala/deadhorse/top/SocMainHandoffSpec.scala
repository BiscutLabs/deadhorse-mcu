package deadhorse.top

import deadhorse.lib.RegisterInitializationSeed.{settings => registerSeedSettings}

import chisel3._
import chisel3.simulator.{ChiselSim, Settings}
import chisel3.testing.HasTestingDirectory
import deadhorse.lib.{ClockGate, ClockGateTarget, ResetDistribution}
import java.nio.file.Paths
import org.scalatest.funsuite.AnyFunSuite

class SocMainHandoffBench extends RawModule {
  val phase = IO(Input(Bool()))
  val aon = IO(Input(Clock()))
  val cold = IO(Input(Bool()))
  val warm = IO(Input(Bool()))
  val permit = IO(Input(Bool()))
  val open = IO(Input(Bool()))
  val gatedPhase = IO(Output(Bool()))
  val roots = IO(Output(Vec(2, Bool())))
  val handoffs = IO(Output(Vec(2, Bool())))
  val leaves = IO(Output(Vec(2, Bool())))
  val previous = IO(Output(Vec(2, Bool())))
  val domains = Module(new SocResetDomains)
  domains.mainClock := phase.asClock
  domains.aonClock := aon
  domains.sourceClock := phase.asClock
  domains.scanClock := phase.asClock
  domains.cold_n := cold
  domains.warm_n := warm
  domains.pin_n := true.B
  domains.aonQualified := true.B
  domains.mainQualified := permit
  roots := VecInit(domains.released.coldMain, domains.released.warmMain)
  handoffs := VecInit(domains.released.coldMainHandoff, domains.released.warmMainHandoff)
  val gate = Module(new ClockGate(ClockGateTarget.Model))
  gate.clk_i := phase.asClock
  gate.en_i := open
  gate.test_en_i := false.B
  gatedPhase := gate.clk_o.asBool
  for (i <- 0 until 2) {
    leaves(i) := ResetDistribution(gate.clk_o, handoffs(i), s"handoffLeaf$i")
    previous(i) := ResetDistribution(gate.clk_o, roots(i), s"originalLeaf$i")
  }
}

class SocMainHandoffSpec extends AnyFunSuite with ChiselSim {
  implicit val outputDirectory: HasTestingDirectory = new HasTestingDirectory {
    def getDirectory = Paths.get("build/t44/main-handoff-simulation").toAbsolutePath
  }
  test("gated consumers preserve release edges through cold, warm and permit withdrawal") {
    val gateModel = Paths.get("hw/vendor/ibex_ref/vendor/lowrisc_ip/ip/prim_generic/rtl/prim_generic_clock_gating.sv")
    val settings = Settings.defaultRaw[SocMainHandoffBench].withLibraryPaths(Seq(gateModel.toAbsolutePath.toString))
    val gatePorts = Array("--ckg-name=prim_generic_clock_gating", "--ckg-input=clk_i",
      "--ckg-output=clk_o", "--ckg-enable=en_i", "--ckg-test-enable=test_en_i")
    simulateRaw(new SocMainHandoffBench, settings=settings, firtoolOpts=gatePorts) { d =>
      def compare(): Unit = for (i <- 0 until 2) {
        d.leaves(i).expect(d.previous(i).peek())
      }
      def rise(): Unit = { d.phase.poke(true.B); compare() }
      def fall(): Unit = { d.phase.poke(false.B); compare() }
      def cycle(): Unit = { rise(); fall() }
      d.phase.poke(false.B)
      d.open.poke(false.B)
      d.permit.poke(true.B)
      d.cold.poke(true.B); d.warm.poke(true.B); d.roots(0).peek()
      d.cold.poke(false.B); d.warm.poke(false.B)
      for (i <- 0 until 2) { d.handoffs(i).expect(false.B); d.leaves(i).expect(false.B) }
      d.aon.step(4)
      d.cold.poke(true.B); d.warm.poke(true.B)
      d.aon.step(16)
      cycle(); rise()
      for (i <- 0 until 2) { d.roots(i).expect(true.B); d.handoffs(i).expect(false.B) }
      fall()
      for (i <- 0 until 2) { d.handoffs(i).expect(true.B); d.leaves(i).expect(false.B) }
      d.open.poke(true.B); d.gatedPhase.expect(false.B)
      rise(); d.gatedPhase.expect(true.B); fall(); cycle()
      for (i <- 0 until 2) d.leaves(i).expect(true.B)
      d.permit.poke(false.B); cycle(); rise()
      d.handoffs(1).expect(false.B); d.leaves(1).expect(false.B); d.leaves(0).expect(true.B)
      fall(); d.permit.poke(true.B); cycle(); rise()
      d.roots(1).expect(true.B); d.handoffs(1).expect(false.B); fall()
      d.handoffs(1).expect(true.B); cycle(); cycle(); d.leaves(1).expect(true.B)
      rise(); d.warm.poke(false.B)
      d.leaves(1).expect(false.B); d.leaves(0).expect(true.B); compare()
      d.warm.poke(true.B); d.handoffs(1).expect(false.B)
      d.cold.poke(false.B); d.leaves(0).expect(false.B); compare()
    }
  }
}
