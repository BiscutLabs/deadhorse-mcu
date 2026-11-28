package deadhorse.lib

/** Pass the T44 campaign seed to Verilator before model construction.
  * Each fixture retains its existing register, memory and assertion settings.
  */
object RegisterInitializationSeed {
  implicit val settings: svsim.CommonSettingsModifications = original =>
    sys.env.get("DEADHORSE_SIM_SEED").fold(original) { value =>
      val seed = value.toLong
      require(seed > 0 && seed <= Int.MaxValue, "SIM_SEED_RANGE")
      println(s"SOC_SIMULATION_SEED=$seed")
      val simulation = original.simulationSettings
      original.copy(simulationSettings = simulation.copy(
        plusArgs = simulation.plusArgs :+ new svsim.PlusArg(s"verilator+seed+$seed", None)))
    }
}
