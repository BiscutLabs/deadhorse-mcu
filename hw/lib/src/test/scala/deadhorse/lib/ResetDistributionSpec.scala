package deadhorse.lib

import deadhorse.lib.RegisterInitializationSeed.{settings => registerSeedSettings}

import chisel3._
import chisel3.simulator.ChiselSim
import chisel3.testing.HasTestingDirectory
import java.nio.file.Paths
import org.scalatest.funsuite.AnyFunSuite

class ResetDistributionBench(late: Boolean=false) extends RawModule {
  val clock=IO(Input(Bool()));val parent_n=IO(Input(Bool()))
  val out=IO(Output(Vec(3,Bool())))
  for(i<-0 until 3) {
    val d=Module(new ResetDistribution(if(late && i==2) 3 else 2))
    d.clk:=clock.asClock;d.parent_n:=parent_n;out(i):=d.released
  }
}

class ResetDistributionSpec extends AnyFunSuite with ChiselSim {
  implicit val outputDirectory: HasTestingDirectory=new HasTestingDirectory {
    def getDirectory=Paths.get("build/t44/distribution-simulation").toAbsolutePath
  }
  def exercise(d: ResetDistributionBench): Unit={
    // Initialize two-state simulator scheduling while reset is held. Subsequent
    // assertions below are tested without any clock, from released state.
    d.clock.poke(false.B);d.parent_n.poke(true.B);d.out(0).peek()
    d.parent_n.poke(false.B)
    var observation=0
    def check(value: Boolean): Unit={
      observation+=1
      d.out.zipWithIndex.foreach {case(p,i)=>
        assert(p.peek().litToBoolean==value,s"RELEASE_DISTRIBUTION_EDGE observation=$observation leaf=$i")
      }
    }
    def edge(): Unit={d.clock.poke(true.B);d.out(0).peek();d.clock.poke(false.B);d.out(0).peek()}
    edge();edge()
    check(false)
    for(_<-0 until 8) {
      d.parent_n.poke(true.B);check(false) // no clock: no release
      edge();check(false);edge();check(true)
      edge();check(true)
      // Full assertion/release between edges must rearm every leaf.
      d.parent_n.poke(false.B);check(false)
      d.parent_n.poke(true.B);check(false)
      edge();check(false)
      // Reassert while qualification is incomplete, with clock stopped high.
      d.clock.poke(true.B);d.out(0).peek()
      d.parent_n.poke(false.B);check(false)
      d.parent_n.poke(true.B);check(false)
      d.clock.poke(false.B);check(false)
      edge();check(false);edge();check(true)
      d.parent_n.poke(false.B);check(false)
    }
  }
  test("balanced leaves assert without clocks and release on the second local edge") {
    simulateRaw(new ResetDistributionBench)(exercise)
  }
  test("one late leaf fails the release-order check") {
    val e=intercept[Throwable] {simulateRaw(new ResetDistributionBench(late=true))(exercise)}
    assert(Iterator.iterate(e)(_.getCause).takeWhile(_!=null)
      .exists(x=>Option(x.getMessage).exists(_.contains("RELEASE_DISTRIBUTION_EDGE"))))
  }
}
