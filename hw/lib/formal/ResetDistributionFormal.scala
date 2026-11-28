package deadhorse.lib

import chisel3._
import circt.stage.ChiselStage

/** Independent edge-count model; arbitrary parent assertion/release. */
class ResetDistributionFormal(variant: String) extends RawModule {
  val clk=IO(Input(Clock()));val reset_n=IO(Input(Bool()))
  val leaves=(0 until 3).map {i=>
    val d=Module(new ResetDistribution(if(variant=="corrupt" && i==2) 3 else 2))
    d.clk:=clk;d.parent_n:=reset_n;d
  }
  withClockAndReset(clk,(!reset_n).asAsyncReset) {
    val age=RegInit(0.U(2.W))
    when(age<2.U) {age:=age+1.U}
    if(variant=="cover") {
      cover(leaves.map(_.released).reduce(_ && _))
    } else {
      for(d<-leaves) {assert(d.released===(age===2.U))}
      assert(leaves(0).released===leaves(1).released)
      assert(leaves(1).released===leaves(2).released)
    }
  }
}

object EmitResetDistributionFormal extends App {
  require(args.length==1)
  for(v<-Seq("correct","corrupt","cover"))
    ChiselStage.emitSystemVerilogFile(chisel3.layer.elideBlocks(new ResetDistributionFormal(v)),
      Array("--target-dir",s"${args(0)}/$v"),Array("--disable-all-randomization",
        "--verification-flavor=immediate","--lower-to-core","-strip-debug-info"))
}
