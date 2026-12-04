package deadhorse.top

import _root_.circt.stage.ChiselStage
import deadhorse.lib.ClockGateTarget
import java.nio.file.Paths

/** Reuse the production assembly and the external T46 analog-model socket. */
object EmitSocFpga extends App {
  require(args.length == 1 || Set(2, 3).contains(args.length) && args(1) == "--unified-32")
  val unified = args.length > 1
  val output = Paths.get(args(0)).normalize
  require(output.startsWith(Paths.get("build")) && output.getNameCount > 1)
  val c = new SocI1Config(fpgaUnifiedSram = unified)
  val rom = if (unified) args.lift(2).getOrElse("build/flight/F01/unified-rom32/rom.hex") else "build/t36/rom/rom.hex"
  require(Paths.get(rom).normalize.startsWith(Paths.get("build")) && !Paths.get(rom).isAbsolute)
  ChiselStage.emitSystemVerilogFile(
    new DeadhorseSoc("build/t20/map/soc.json", c.uart, rom, banks = if (unified) 8 else 4,
      gateTarget = ClockGateTarget.Fpga, i1Config = Some(c), analogModels = true) {
      override def desiredName = "SocAnalogModelTest"
    },
    Array("--target-dir", output.toString),
    Array("--disable-all-randomization", "--strip-debug-info", "--preserve-values=named",
      "--verification-flavor=immediate", "--lower-to-core"))
}
