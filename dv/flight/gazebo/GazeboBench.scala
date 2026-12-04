package deadhorse.flight

import chisel3._
import chisel3.util._
import deadhorse.lib.CdcSync
import _root_.circt.stage.ChiselStage

/** External-only Nexys bench peripheral. The computer owns sensor samples;
  * actuator observations are taken from the board I/O buffers.
  */
class GazeboBench(verifyQueue: Boolean = false, corruptQueue: Boolean = false) extends RawModule {
  val clk = IO(Input(Clock()))
  val up = IO(Input(Bool()))
  val serialIn = IO(Input(Bool()))
  val serialOut = IO(Output(Bool()))
  val cs = IO(Input(Bool()))
  val sclk = IO(Input(Bool()))
  val mosi = IO(Input(Bool()))
  val miso = IO(Output(Bool()))
  val ready = IO(Output(Bool()))
  val actuator = IO(Input(UInt(9.W)))
  val disabled = IO(Input(UInt(9.W)))
  // Formal cutpoints exercise queue operations at every clock edge. The pin
  // integration test supplies the framing, CRC and SPI transaction evidence.
  val decoded = if (verifyQueue) Some(IO(Input(new Bundle {
    val push = Bool()
    val pop = Bool()
    val clear = Bool()
    val word = UInt(112.W)
  }))) else None
  val pinSync = Module(new CdcSync(22))
  pinSync.clk := clk
  pinSync.reset_n := true.B
  // Every line is a separate stable level. SPI runs with multiple sampling
  // edges per half-cycle; do not use this structure for atomic payload words.
  pinSync.in := Cat(disabled, actuator, cs, sclk, mosi, serialIn)
  val sampled = pinSync.out

  withClockAndReset(clk, !up) {
    val rx = sampled(0)
    val dataIn = sampled(1)
    val clockIn = sampled(2)
    val deselected = sampled(3)
    val level = sampled(12,4)
    val enabled = ~sampled(21,13)

    val received = WireDefault(false.B)
    val frameError = WireDefault(false.B)
    val rxByte = RegInit(0.U(8.W))
    val rxBit = RegInit(0.U(4.W))
    val rxWait = RegInit(0.U(6.W))
    val rxActive = RegInit(false.B)
    // 48 MHz / 52 cycles = 923077 baud (+0.16% vs FTDI 921600).
    when(!rxActive && !rx) {
      rxActive := true.B
      rxWait := 25.U
      rxBit := 0.U
    }.elsewhen(rxActive) {
      when(rxWait =/= 0.U) { rxWait := rxWait - 1.U }
      .otherwise {
        rxWait := 51.U
        rxBit := rxBit + 1.U
        when(rxBit === 0.U && rx) { rxActive := false.B }
        when(rxBit >= 1.U && rxBit <= 8.U) { rxByte := Cat(rx, rxByte(7,1)) }
        when(rxBit === 9.U) {
          rxActive := false.B
          received := rx
          frameError := !rx
        }
      }
    }

    def crcByte(crc: UInt, b: UInt): UInt = {
      val start = crc ^ Cat(b, 0.U(8.W))
      (0 until 8).foldLeft(start) { (v, _) =>
        Cat(v(14,0),false.B) ^ Mux(v(15), "h1021".U(16.W), 0.U(16.W))
      }
    }
    val pos = RegInit(0.U(5.W))
    val interbyte = RegInit(0.U(17.W))
    val body = Reg(Vec(15,UInt(8.W)))
    val check = RegInit("hffff".U(16.W))
    val checkLo = Reg(UInt(8.W))
    val complete = received && pos === 18.U
    val checksumOK = Cat(rxByte,checkLo) === check
    val op = body(0)
    val token = Cat(body(2),body(1))
    val ackToken = RegInit(0.U(16.W))
    val sending = RegInit(false.B)
    val snapshot = RegInit(false.B)
    val accept = complete && checksumOK && !sending && !snapshot
    val clear = decoded.map(_.clear).getOrElse(accept && op === 3.U)
    val push = decoded.map(_.push).getOrElse(accept && op === 1.U)
    val incoming = Cat(body.slice(3,15).reverse)
    when(received) {
      interbyte := 0.U
      when(pos === 0.U) { pos := Mux(rxByte === 68.U, 1.U, 0.U) }
      .elsewhen(pos === 1.U) {
        pos := Mux(rxByte === 72.U, 2.U, Mux(rxByte === 68.U, 1.U, 0.U))
        check := "hffff".U
      }.elsewhen(pos < 17.U) {
        body((pos - 2.U)(3,0)) := rxByte
        check := crcByte(check,rxByte)
        pos := pos + 1.U
      }.elsewhen(pos === 17.U) { checkLo := rxByte; pos := 18.U }
      .otherwise { pos := 0.U }
    }.elsewhen(pos =/= 0.U) {
      interbyte := interbyte + 1.U
      when(interbyte === 95999.U) {pos := 0.U}
    }
    snapshot := accept
    when(accept) { ackToken := token }

    val sub = RegInit(0.U(6.W))
    val us = RegInit(0.U(32.W))
    sub := Mux(sub === 47.U,0.U,sub+1.U)
    when(sub === 47.U) { us := us+1.U }

    val take = Wire(Bool())
    val pending = RegInit(0.U(2.W))
    val first = RegInit(0.U(112.W))
    val second = RegInit(0.U(112.W))
    val sample = decoded.map(_.word).getOrElse(Cat(token,incoming))
    val admit = push && (pending < 2.U || take)
    when(clear) { pending := 0.U }
    .otherwise {
      when(take && pending === 2.U) { first := (if (corruptQueue) first else second) }
      when(admit) {
        when(pending === 0.U || (take && pending === 1.U)) { first := sample }
        .otherwise { second := sample }
      }
      when(admit =/= take) { pending := Mux(admit,pending+1.U,pending-1.U) }
    }
    val drdyGap = RegInit(0.U(6.W))
    when(take || clear) { drdyGap := 48.U }
    .elsewhen(drdyGap =/= 0.U) { drdyGap := drdyGap-1.U }
    ready := pending =/= 0.U && drdyGap === 0.U

    val prevClk = RegNext(clockIn,false.B)
    val prevCs = RegNext(deselected,true.B)
    val rising = !prevClk && clockIn
    val falling = prevClk && !clockIn
    val bits = RegInit(0.U(9.W))
    val command = RegInit(0.U(8.W))
    val packet = RegInit(0.U(112.W))
    val fresh = RegInit(false.B)
    val start = RegInit(0.U(32.W))
    val raw = RegInit(0.U(96.W))
    val drive = RegInit(false.B)
    val seen = RegInit(false.B)
    val consumed = RegInit(0.U(16.W))
    val startSeen = RegInit(0.U(32.W))
    val endSeen = RegInit(0.U(32.W))
    val countSeen = RegInit(0.U(32.W))
    val wireSeen = RegInit(0.U(96.W))
    val dataBurst = command === "h8c".U
    val finish = deselected && !prevCs
    val lengthOK = bits === 112.U || bits === 128.U
    take := !clear && decoded.map(_.pop).getOrElse(finish && dataBurst && fresh && lengthOK) && pending =/= 0.U
    if (verifyQueue) {
      val reference = Reg(Vec(2, UInt(112.W)))
      val rd = RegInit(false.B)
      val wr = RegInit(false.B)
      val size = RegInit(0.U(2.W))
      val pop = decoded.get.pop && size =/= 0.U
      val put = decoded.get.push && (size =/= 2.U || pop)
      when(clear) { rd := false.B; wr := false.B; size := 0.U }
      .otherwise {
        when(put) { reference(wr) := sample; wr := !wr }
        when(pop) { rd := !rd }
        size := size + put - pop
      }
      assert(pending <= 2.U)
      assert(pending === size)
      assert((rd === wr) === (size =/= 1.U))
      when(size =/= 0.U) { assert(first === reference(rd)) }
      when(size === 2.U) { assert(second === reference(!rd)) }
      cover(size===2.U && pop && put && !clear)
      cover(size===2.U && !pop && decoded.get.push && !clear)
    }
    when(clear) { fresh := false.B; seen := false.B; countSeen := 0.U }
    when(prevCs && !deselected) {
      start := us
      packet := first
      fresh := pending =/= 0.U && drdyGap === 0.U && !clear
    }
    when(deselected) { bits := 0.U; drive := false.B }
    .otherwise {
      when(rising) {
        when(bits =/= 511.U) { bits := bits + 1.U }
        when(bits < 8.U) { command := Cat(command(6,0),dataIn) }
        when(bits >= 16.U && bits < 112.U) { raw := Cat(raw(94,0),drive) }
      }
      when(falling) {
        val index = bits(6,3) - 2.U
        val addr = command(6,0) + index
        val axes = packet(95,0).asTypeOf(Vec(12,UInt(8.W)))
        val byte = MuxLookup(addr,0.U)(Seq(
          0.U -> "h24".U, 3.U -> Mux(fresh,"hc0".U,0.U),
          27.U -> Mux(fresh,"hc0".U,0.U)
        ) ++ (0 until 12).map(i => (12+i).U -> axes(i)))
        drive := bits >= 16.U && command(7) && byte(~bits(2,0))
      }
    }
    miso := drive
    when(take) {
      seen := true.B
      consumed := packet(111,96)
      startSeen := start
      endSeen := us
      countSeen := countSeen+1.U
      wireSeen := raw
    }

    val previous = RegNext(level & enabled,0.U)
    val armed = RegInit(VecInit(Seq.fill(9)(false.B)))
    val valid = RegInit(VecInit(Seq.fill(9)(false.B)))
    val hadRise = RegInit(VecInit(Seq.fill(9)(false.B)))
    val riseAt = Reg(Vec(9,UInt(32.W)))
    val duration = Reg(Vec(9,UInt(16.W)))
    val lastRise = RegInit(VecInit(Seq.fill(9)(0.U(32.W))))
    val widths = RegInit(VecInit(Seq.fill(9)(0.U(16.W))))
    val periods = RegInit(VecInit(Seq.fill(9)(0.U(16.W))))
    for (i <- 0 until 9) {
      when(clear || !enabled(i)) { armed(i) := false.B; valid(i) := false.B; hadRise(i) := false.B }
      .elsewhen(!previous(i) && level(i)) {
        val delta = us-riseAt(i)
        duration(i) := Mux(hadRise(i) && delta < 65536.U,delta(15,0),0.U)
        riseAt(i) := us
        hadRise(i) := true.B
        armed(i) := true.B
      }.elsewhen(previous(i) && !level(i) && armed(i)) {
        val delta = us-riseAt(i)
        armed(i) := false.B
        valid(i) := delta > 0.U && delta < 65536.U && duration(i) =/= 0.U
        lastRise(i) := riseAt(i)
        widths(i) := delta(15,0)
        periods(i) := duration(i)
      }
    }
    val flags = RegInit(0.U(5.W))
    val spiError = finish && dataBurst && (!lengthOK || !fresh)
    val badCmd = complete && checksumOK && !(op===1.U || op===2.U || op===3.U)
    val errs = Cat(spiError,complete && checksumOK && (sending||snapshot),push && !admit,
        frameError || badCmd || interbyte === 95999.U,complete && !checksumOK)
    flags := Mux(clear,0.U,flags | errs)

    // Capture on the clock after accepting a request, including resulting queue
    // or error updates. UART framing never samples a live PWM or SPI counter.
    def le(value: UInt, n: Int): Seq[UInt] = (0 until n).map(i => value.pad(8*n)(8*i+7,8*i))
    val payload = Seq("h81".U(8.W)) ++ le(ackToken,2) ++
      Seq(Cat(0.U(2.W),seen,flags),pending.pad(8)) ++ le(consumed,2) ++ le(us,4) ++
      le(startSeen,4) ++ le(endSeen,4) ++ le(countSeen,4) ++
      (0 until 12).map(i => wireSeen(95-8*i,88-8*i)) ++ le(enabled,2) ++ le(valid.asUInt,2) ++
      (0 until 9).flatMap(i=>le(lastRise(i),4) ++ le(widths(i),2) ++ le(periods(i),2))
    require(payload.length == 111)
    val frame = Reg(UInt((111*8).W))
    val wirePos = RegInit(0.U(7.W))
    val txCheck = RegInit("hffff".U(16.W))
    val txShift = RegInit(1023.U(10.W))
    val txCount = RegInit(0.U(4.W))
    val txWait = RegInit(0.U(6.W))
    when(snapshot) {
      frame := Cat(payload.reverse)
      wirePos := 0.U
      txCheck := "hffff".U
      sending := true.B
    }
    when(txCount =/= 0.U) {
      when(txWait =/= 0.U) { txWait := txWait-1.U }
      .otherwise {
        txShift := Cat(true.B,txShift(9,1))
        txCount := txCount-1.U
        txWait := 51.U
      }
    }.elsewhen(sending) {
      val inBody = wirePos >= 2.U && wirePos < 113.U
      val byte = MuxLookup(wirePos,frame(7,0))(Seq(
        0.U -> 68.U, 1.U -> 72.U, 113.U -> txCheck(7,0), 114.U -> txCheck(15,8)))
      txShift := Cat(true.B,byte,false.B)
      txCount := 10.U
      txWait := 51.U
      when(inBody) { txCheck := crcByte(txCheck,byte); frame := frame >> 8 }
      wirePos := wirePos + 1.U
      when(wirePos === 114.U) { sending := false.B }
    }
    serialOut := txShift(0)
  }
}

object EmitGazeboBench extends App {
  require(args.length == 1)
  ChiselStage.emitSystemVerilogFile(new GazeboBench, Array("--target-dir",args(0)),
    Array("--disable-all-randomization","--strip-debug-info"))
}

object EmitGazeboQueueFormal extends App {
  require(args.length == 1)
  for ((name, fault) <- Seq(("normal",false),("corrupt",true))) {
    ChiselStage.emitSystemVerilogFile(chisel3.layer.elideBlocks(new GazeboBench(true,fault)),
      Array("--target-dir",s"${args(0)}/$name"),
      Array("--disable-all-randomization","--strip-debug-info","--verification-flavor=immediate"))
  }
}
