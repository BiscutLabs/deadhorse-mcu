package deadhorse.flight

import chisel3._
import chisel3.util._
import deadhorse.lib.CdcSync
import _root_.circt.stage.ChiselStage

object StreamBytes {
  def le(value: UInt, n: Int): Seq[UInt] = (0 until n).map(i => value.pad(8*n)(8*i+7,8*i))
  def pack(bytes: Seq[UInt]): UInt = Cat(bytes.reverse)
  def crc(crc: UInt, byte: UInt): UInt = (0 until 8).foldLeft(crc ^ Cat(byte,0.U(8.W))) {
    (v, _) => Cat(v(14,0),false.B) ^ Mux(v(15),"h1021".U(16.W),0.U(16.W))
  }
}

/** Sample 8N1 at the center of each bit, independent of the transmitting machine. */
class StreamUartRx(period: Int) extends Module {
  val io = IO(new Bundle {
    val line = Input(Bool()); val valid = Output(Bool()); val error = Output(Bool()); val data = Output(UInt(8.W))
  })
  val active = RegInit(false.B)
  val bit = RegInit(0.U(4.W))
  val waitFor = RegInit(0.U(log2Ceil(period).W))
  val data = RegInit(0.U(8.W))
  io.valid := false.B
  io.error := false.B
  io.data := data
  when(!active && !io.line) { active := true.B; bit := 0.U; waitFor := (period/2-1).U }
  .elsewhen(active) {
    when(waitFor =/= 0.U) { waitFor := waitFor-1.U }
    .otherwise {
      waitFor := (period-1).U; bit := bit+1.U
      when(bit === 0.U && io.line) { active := false.B }
      when(bit >= 1.U && bit <= 8.U) { data := Cat(io.line,data(7,1)) }
      when(bit === 9.U) { active := false.B; io.valid := io.line; io.error := !io.line }
    }
  }
}

class StreamUartTx(period: Int, remainder: Int=0, denominator: Int=1) extends Module {
  val io = IO(new Bundle {
    val in = Flipped(Decoupled(UInt(8.W))); val line = Output(Bool())
  })
  val shift = RegInit(1023.U(10.W))
  val remaining = RegInit(0.U(4.W))
  val waitFor = RegInit(0.U(log2Ceil(period).W))
  val nextWait = WireDefault((period-1).U(log2Ceil(period).W))
  if(remainder>0){
    val fraction=RegInit(0.U(log2Ceil(denominator).W))
    val sum=fraction+&remainder.U
    val extra=sum>=denominator.U
    nextWait:=Mux(extra,period.U,(period-1).U)
    when(io.in.fire || (remaining=/=0.U && waitFor===0.U && remaining=/=1.U)){
      fraction:=Mux(extra,sum-denominator.U,sum)
    }
  }
  io.in.ready := remaining === 0.U
  io.line := shift(0)
  when(io.in.fire) {
    shift := Cat(true.B,io.in.bits,false.B); remaining := 10.U; waitFor := nextWait
  }.elsewhen(remaining =/= 0.U) {
    when(waitFor =/= 0.U) { waitFor := waitFor-1.U }
    .otherwise { shift := Cat(true.B,shift(9,1)); remaining := remaining-1.U; waitFor := nextWait }
  }
}

class StreamEvent extends Bundle {
  val kind = UInt(8.W); val length = UInt(6.W); val sequence = UInt(32.W); val payload = UInt((57*8).W)
}

class NetworkByte extends Bundle {
  val data = UInt(8.W)
  val last = Bool()
}

class NetworkFixturePort extends Bundle {
  val rx = Flipped(Valid(new NetworkByte))
  val rxError = Input(Bool())
  val tx = Decoupled(new NetworkByte)
}

class StreamTransmitter(network: Boolean = false) extends Module {
  val io = IO(new Bundle {
    val session = Input(UInt(16.W)); val event = Flipped(Decoupled(new StreamEvent)); val line = Output(Bool())
  })
  val bytes = if (network) Some(IO(Decoupled(new NetworkByte))) else None
  val uart = if (network) None else Some(Module(new StreamUartTx(52)))
  val active = RegInit(false.B)
  val position = RegInit(0.U(7.W))
  val length = Reg(UInt(7.W))
  val crc = RegInit("hffff".U(16.W))
  val data = Reg(UInt((65*8).W))
  io.event.ready := !active
  io.line := uart.map(_.io.line).getOrElse(true.B)
  val end = length + 10.U
  val body = position >= 2.U && position < end
  val octet = MuxLookup(position,data(7,0))(Seq(0.U->68.U,1.U->50.U,end->crc(7,0),(end+1.U)->crc(15,8)))
  uart.foreach { u => u.io.in.valid := active; u.io.in.bits := octet }
  bytes.foreach { b => b.valid := active; b.bits.data := octet; b.bits.last := position === end+1.U }
  val sent = uart.map(_.io.in.fire).getOrElse(bytes.get.fire)
  when(io.event.fire) {
    val e = io.event.bits
    data := Cat(e.payload,e.sequence,io.session,e.length.pad(8),e.kind)
    length := e.length; position := 0.U; active := true.B; crc := "hffff".U
  }.elsewhen(sent) {
    when(body) { data := data >> 8; crc := StreamBytes.crc(crc,octet) }
    position := position+1.U
    when(position === end+1.U) { active := false.B }
  }
}

/** A bounded host packet receiver. The commit strobe follows both CRC bytes. */
class StreamReceiver(reloadable: Boolean = false, network: Boolean = false) extends Module {
  val io = IO(new Bundle {
    val line = Input(Bool()); val valid = Output(Bool()); val error = Output(Bool())
    val kind = Output(UInt(8.W)); val session = Output(UInt(16.W)); val sequence = Output(UInt(32.W))
    val payload = Output(UInt((26*8).W));val length=Output(UInt(6.W))
  })
  val bytes = if (network) Some(IO(Flipped(Valid(new NetworkByte)))) else None
  val rxError = if (network) Some(IO(Input(Bool()))) else None
  val uart = if (network) None else Some(Module(new StreamUartRx(52)))
  uart.foreach(_.io.line := io.line)
  val byteValid = uart.map(_.io.valid).getOrElse(bytes.get.valid)
  val byteError = uart.map(_.io.error).getOrElse(rxError.get && byteValid)
  val pos = RegInit(0.U(6.W))
  val body = Reg(Vec(34,UInt(8.W)))
  val length = RegInit(0.U(6.W))
  val crc = RegInit("hffff".U(16.W))
  val low = Reg(UInt(8.W))
  val idle = RegInit(0.U(21.W))
  val data = uart.map(_.io.data).getOrElse(bytes.get.bits.data)
  val end = length + 10.U
  val loaderSizes = if (reloadable)
    Seq(0x10 -> 0, 0x11 -> 0, 0x12 -> 16, 0x13 -> 0, 0x14 -> 4, 0x15 -> 0)
      .map { case (kind, size) => kind.U -> (data === size.U) }
  else Seq.empty
  val sizeOK = MuxLookup(body(0),false.B)((1 to 4).map(i=>i.U->(data===0.U)) ++
    Seq(5.U->(data===20.U),6.U->(data>=4.U && data<=26.U)) ++ loaderSizes)
  io.length:=length
  io.kind := body(0); io.session := Cat(body(3),body(2)); io.sequence := StreamBytes.pack(body.slice(4,8))
  io.payload := StreamBytes.pack(body.slice(8,34))
  val reject = if (network) {
    val dropping = RegInit(false.B)
    val last = bytes.get.bits.last
    val malformed = byteError || (pos === 0.U && data =/= 68.U) ||
      (pos === 1.U && data =/= 50.U) || (pos === 3.U && !sizeOK) ||
      (last =/= (pos >= 10.U && pos === end+1.U))
    when(byteValid) { dropping := !last && (dropping || malformed) }
    byteValid && (dropping || malformed)
  } else byteError
  io.valid := false.B; io.error := reject
  when(reject) { pos := 0.U }
  .elsewhen(byteValid) {
    idle := 0.U
    when(pos===0.U) { when(data===68.U){pos:=1.U} }
    .elsewhen(pos===1.U) { pos:=Mux(data===50.U,2.U,Mux(data===68.U,1.U,0.U)); crc:="hffff".U }
    .elsewhen(pos===3.U && !sizeOK) { pos:=0.U; io.error:=true.B }
    .elsewhen(pos<10.U || pos<end) {
      body((pos-2.U)(5,0)):=data; crc:=StreamBytes.crc(crc,data); pos:=pos+1.U
      when(pos===3.U){length:=data(5,0)}
    }.elsewhen(pos===end) {low:=data; pos:=pos+1.U}
    .otherwise { io.valid:=Cat(data,low)===crc; io.error:=Cat(data,low)=/=crc; pos:=0.U }
  }.elsewhen(pos=/=0.U) {
    idle:=idle+1.U
    when(idle===1439999.U){pos:=0.U;io.error:=true.B}
  }
}

/** FIFO entries keep the host sequence and axes intact across every SPI read. */
class StreamFifo(width: Int, depth: Int, verify: Boolean=false, corrupt: Boolean=false) extends Module {
  require(isPow2(depth) && depth >= 2)
  val io=IO(new Bundle {
    val in=Flipped(Decoupled(UInt(width.W))); val out=Decoupled(UInt(width.W)); val count=Output(UInt(log2Ceil(depth+1).W))
  })
  val rd=RegInit(0.U(log2Ceil(depth).W)); val wr=RegInit(0.U(log2Ceil(depth).W))
  val count=RegInit(0.U(log2Ceil(depth+1).W))
  val memory=Mem(depth,UInt(width.W))
  io.out.valid:=count=/=0.U; io.out.bits:=memory(rd)
  io.in.ready:=count<depth.U || io.out.fire
  io.count:=count
  when(io.in.fire){memory(wr):=io.in.bits;wr:=wr+1.U}
  when(io.out.fire){rd:=(if(corrupt) rd else rd+1.U)}
  when(io.in.fire=/=io.out.fire){count:=Mux(io.in.fire,count+1.U,count-1.U)}
  if(verify){
    assert(count<=depth.U)
    assert((wr-rd)===count(log2Ceil(depth)-1,0))
    val stalled=RegNext(io.out.valid && !io.out.ready,false.B)
    val observed=RegNext(io.out.bits)
    when(stalled){assert(io.out.valid);assert(io.out.bits===observed)}
    cover(count===depth.U && io.in.fire && io.out.fire)
    cover(count===depth.U && io.in.valid && !io.out.ready)
  }
}
/** Independent, physically clocked BMI270 read peer with evidence of bits sent on MISO. */
class StreamBmi extends Module {
  val io=IO(new Bundle {
    val cs=Input(Bool()); val sclk=Input(Bool()); val mosi=Input(Bool()); val miso=Output(Bool())
    val sample=Input(UInt(128.W)); val pending=Input(Bool()); val us=Input(UInt(32.W)); val clear=Input(Bool())
    val got=Output(Bool()); val error=Output(Bool()); val sequence=Output(UInt(32.W))
    val started=Output(UInt(32.W)); val duration=Output(UInt(16.W)); val raw=Output(UInt(96.W))
  })
  val prevClk=RegNext(io.sclk,false.B); val prevCs=RegNext(io.cs,true.B)
  val rising= !prevClk && io.sclk; val falling=prevClk && !io.sclk
  val bits=RegInit(0.U(9.W)); val cmd=RegInit(0.U(8.W))
  val frame=RegInit(0.U(128.W)); val fresh=RegInit(false.B); val start=RegInit(0.U(32.W))
  val raw=RegInit(0.U(96.W)); val drive=RegInit(false.B)
  when(prevCs && !io.cs){frame:=io.sample;fresh:=io.pending;start:=io.us}
  when(io.clear){fresh:=false.B}
  when(io.cs){bits:=0.U;drive:=false.B}
  .otherwise{
    when(rising){
      when(bits=/=511.U){bits:=bits+1.U}
      when(bits<8.U){cmd:=Cat(cmd(6,0),io.mosi)}
      when(bits>=16.U && bits<112.U){raw:=Cat(raw(94,0),drive)}
    }
    when(falling){
      val offset=bits(6,3)-2.U
      val addr=cmd(6,0)+offset
      val bytes=frame(95,0).asTypeOf(Vec(12,UInt(8.W)))
      val b=MuxLookup(addr,0.U)(Seq(0.U->"h24".U,3.U->Mux(fresh,"hc0".U,0.U)) ++
        (0 until 12).map(i=>(12+i).U->bytes(i)))
      drive:=bits>=16.U && cmd(7) && b(~bits(2,0))
    }
  }
  val finish=io.cs && !prevCs && cmd==="h8c".U && !io.clear
  io.got:=finish && fresh && bits===128.U
  io.error:=finish && (!fresh || bits=/=128.U)
  io.miso:=drive; io.sequence:=frame(127,96); io.started:=start; io.duration:=(io.us-start)(15,0)
  io.raw:=StreamBytes.pack((0 until 12).map(i=>raw(95-8*i,88-8*i)))
}

/** Frame events use a complete, previous PWM epoch. The first enabled rising
  * edge of the next epoch cannot overwrite the previous widths or start time. */
class StreamPwm extends Module {
  val io=IO(new Bundle {
    val level=Input(UInt(9.W)); val enabled=Input(UInt(9.W)); val us=Input(UInt(32.W))
    val consumed=Input(UInt(32.W)); val running=Input(Bool()); val clear=Input(Bool())
    val event=Valid(new StreamEvent)
  })
  val prev=RegNext(io.level & io.enabled,0.U); val prevEnable=RegNext(io.enabled,0.U)
  val rising=io.level & io.enabled & ~prev
  val armed=RegInit(0.U(9.W)); val had=RegInit(0.U(9.W)); val saved=RegInit(0.U(9.W))
  val at=RegInit(VecInit(Seq.fill(9)(0.U(32.W))))
  val rise=RegInit(VecInit(Seq.fill(9)(0.U(32.W))))
  val width=RegInit(VecInit(Seq.fill(9)(0.U(16.W))))
  val period=RegInit(VecInit(Seq.fill(9)(0.U(16.W))))
  val pendingPeriod=RegInit(VecInit(Seq.fill(9)(0.U(16.W))))
  val falling=prev & ~io.level & io.enabled & armed
  val good=Wire(Vec(9,Bool()))
  for(i<-0 until 9){
    val delta=io.us-at(i)
    good(i):=delta>0.U && delta<65536.U && pendingPeriod(i)=/=0.U
    when(rising(i)){
      pendingPeriod(i):=Mux(had(i) && delta<65536.U,delta(15,0),0.U)
      at(i):=io.us
    }
    when(falling(i)){rise(i):=at(i);width(i):=delta(15,0);period(i):=pendingPeriod(i)}
  }
  armed:=(armed | rising) & ~falling & io.enabled
  had:=(had | rising) & io.enabled
  saved:=((saved & ~falling) | (falling & good.asUInt)) & io.enabled
  val priorEdge=RegInit(0.U(32.W)); val priorSeq=RegInit(0.U(32.W)); val haveFrame=RegInit(false.B)
  val sequence=RegInit(0.U(32.W)); val fence=RegInit(0.U(32.W))
  val start=rising.orR && (!haveFrame || (io.us-priorEdge)>=3000.U)
  val running=io.running && !io.clear
  val limit=Mux(io.enabled.orR,4005.U,4000.U)
  val emit=running && ((start && haveFrame) || (io.us-fence)>=limit)
  val reference=Mux(start && haveFrame,priorEdge,io.us)
  val channelGood=Wire(Vec(9,Bool()))
  val groups=(0 until 9).flatMap{i=>
    val skew=(rise(i)-reference).asSInt
    channelGood(i):=start && haveFrame && saved(i) && io.enabled(i) && prevEnable(i) && skew>=(-127).S && skew<=127.S
    Seq(width(i),period(i)).flatMap(v=>StreamBytes.le(Mux(channelGood(i),v,0.U),2)) ++
      Seq(Mux(channelGood(i),skew.asUInt(7,0),0.U))
  }
  when(start && running){ priorEdge:=io.us; priorSeq:=io.consumed; haveFrame:=true.B; fence:=io.us }
  when(emit){ sequence:=sequence+1.U; fence:=io.us }
  when(!running){haveFrame:=false.B;fence:=io.us}
  when(io.clear){sequence:=0.U;had:=0.U;armed:=0.U;saved:=0.U}
  io.event.valid:=emit
  io.event.bits.kind:="h83".U;io.event.bits.length:=57.U;io.event.bits.sequence:=sequence+1.U
  io.event.bits.payload:=StreamBytes.pack(StreamBytes.le(reference,4) ++ StreamBytes.le(Mux(start,priorSeq,io.consumed),4) ++
    StreamBytes.le(io.enabled,2) ++ StreamBytes.le(channelGood.asUInt,2) ++ groups)
}

class StreamBench(protected val reloadId: Option[BigInt] = None, network: Boolean = false) extends RawModule {
  protected def imagePort(rx: StreamReceiver, allowed: Bool, start: Bool, running: Bool,
                          ready: Bool): Option[ValidIO[StreamEvent]] = None
  val ethernet = if (network) Some(IO(new NetworkFixturePort)) else None
  val clk=IO(Input(Clock())); val up=IO(Input(Bool())); val serialIn=IO(Input(Bool())); val serialOut=IO(Output(Bool()))
  val cs=IO(Input(Bool()));val sclk=IO(Input(Bool()));val mosi=IO(Input(Bool()));val miso=IO(Output(Bool()))
  val spiDisabled=IO(Input(UInt(3.W)));val actuator=IO(Input(UInt(9.W)));val disabled=IO(Input(UInt(9.W)))
  val crsfTx=IO(Output(Bool()));val crsfSense=IO(Input(Bool()))
  val sync=Module(new CdcSync(25));sync.clk:=clk;sync.reset_n:=true.B
  sync.in:=Cat(spiDisabled,disabled,actuator,cs,sclk,mosi,serialIn)
  val pins=sync.out
  // board_up can fall asynchronously on MMCM lock loss. Terminate it at
  // two raw-clock flops before it reaches any fixture FIFO BRAM control.
  // The board holds up low through the separately qualified startup interval.
  val supply=Module(new CdcSync(1));supply.clk:=clk;supply.reset_n:=true.B;supply.in:=up
  val localUp=supply.out.asBool
  withClockAndReset(clk,!localUp){
    val rx=Module(new StreamReceiver(reloadId.isDefined));rx.io.line:=pins(0)
    val session=RegInit(0.U(16.W))
    val running=RegInit(false.B)
    val imageReady=WireDefault(true.B)
    val netRx = ethernet.map { port =>
      val decoder = Module(new StreamReceiver(network = true))
      decoder.io.line := true.B
      decoder.bytes.get <> port.rx
      decoder.rxError.get := port.rxError
      decoder
    }
    val owner = if (network) Some(RegInit(false.B)) else None
    val launchTicket = if (network) Some(RegInit(0.U(16.W))) else None
    val netLive = if (network) Some(RegInit(false.B)) else None
    val serialStart = rx.io.valid && rx.io.kind === 1.U && rx.io.session =/= 0.U
    val takeSerial = serialStart && (!running || rx.io.sequence === "h52535421".U)
    val takeNet = netRx.map(n => n.io.valid && n.io.kind === 1.U && n.io.session =/= 0.U &&
      n.io.session === launchTicket.get &&
      n.io.sequence === 1.U && imageReady && !running && !serialStart).getOrElse(false.B)
    owner.foreach { route =>
      when(takeSerial) { route := false.B }.elsewhen(takeNet) { route := true.B }
    }
    val fromNet = takeNet || (owner.getOrElse(false.B) && !takeSerial)
    def select(serial: UInt, net: StreamReceiver => UInt): UInt =
      netRx.map(n => Mux(fromNet, net(n), serial)).getOrElse(serial)
    val kind = select(rx.io.kind, _.io.kind)
    val seq = select(rx.io.sequence, _.io.sequence)
    val payload = select(rx.io.payload, _.io.payload)
    val length = select(rx.io.length, _.io.length)
    val sourceSession = select(rx.io.session, _.io.session)
    val valid = netRx.map(n => Mux(fromNet, n.io.valid, rx.io.valid)).getOrElse(rx.io.valid)
    val rxError = netRx.map(n => Mux(fromNet, n.io.error, rx.io.error)).getOrElse(rx.io.error)
    val startRequest = serialStart || takeNet
    val start = if(reloadId.isDefined) takeSerial || takeNet else serialStart
    val allowed = valid && sourceSession === session && session =/= 0.U && (!fromNet || netLive.getOrElse(false.B))
    val go=allowed && kind===2.U && imageReady; val stop=allowed && kind===3.U
    val poll=allowed && kind===4.U
    // UDP may duplicate or reorder datagrams. Never reapply old receiver commands
    // or sensor samples. A gap/starvation remains visible in the physical audit.
    def freshStream(command: Int): Bool = {
      val offered = allowed && kind === command.U
      if (!network) offered else {
        val previous = RegInit(0.U(32.W))
        val delta = seq - previous
        val fresh = delta =/= 0.U && !delta(31)
        val accepted = offered && (!fromNet || fresh)
        when(start) { previous := 0.U }.elsewhen(accepted) { previous := seq }
        accepted
      }
    }
    val put = freshStream(5)
    val pilot = freshStream(6)
    val extraEvent=imagePort(rx,allowed && !fromNet,takeSerial,running,imageReady)
    launchTicket.foreach { ticket =>
      val reply = extraEvent.get
      when(takeSerial || takeNet) { ticket := 0.U }
        .elsewhen(reply.valid && reply.bits.payload(16,0) === "h00014".U) {
          // Only a successful J13 BOOT authorizes the following flight epoch.
          ticket := Mux(session === 65535.U, 1.U, session + 1.U)
        }
      when(takeSerial || stop) { netLive.get := false.B }
        .elsewhen(takeNet) { netLive.get := true.B }
    }
    val eventCount=4+extraEvent.size
    val us=RegInit(0.U(32.W));val sub=RegInit(0.U(6.W));sub:=Mux(sub===47.U,0.U,sub+1.U)
    when(sub===47.U){us:=us+1.U}
    val pace=RegInit(0.U(17.W));val tick=running && pace===95999.U
    pace:=Mux(!running || tick,0.U,pace+1.U)
    val samples=withReset(!localUp || start || stop){Module(new StreamFifo(128,16))}
    samples.io.in.valid:=put;samples.io.in.bits:=Cat(seq,payload(159,64))
    samples.io.out.ready:=tick
    val pending=RegInit(false.B);val active=RegInit(0.U(128.W))
    val bmi=Module(new StreamBmi)
    bmi.io.cs:=pins(3) || pins(24,22).orR; bmi.io.sclk:=pins(2); bmi.io.mosi:=pins(1)
    bmi.io.sample:=active;bmi.io.pending:=pending;bmi.io.us:=us;bmi.io.clear:=start || stop
    miso:=bmi.io.miso
    when(bmi.io.got && bmi.io.sequence===active(127,96)){pending:=false.B}
    when(tick){pending:=samples.io.out.valid; when(samples.io.out.valid){active:=samples.io.out.bits}}
    when(go && samples.io.out.valid && !running){running:=true.B;pace:=0.U}
    when(start || stop){pending:=false.B;running:=false.B}
    when(start){session:=sourceSession}
    val consumed=RegInit(0.U(32.W));when(bmi.io.got){consumed:=bmi.io.sequence}
    when(start){consumed:=0.U}
    val pwm=Module(new StreamPwm);pwm.io.level:=pins(12,4);pwm.io.enabled:= ~pins(21,13)
    pwm.io.us:=us;pwm.io.consumed:=consumed;pwm.io.running:=running;pwm.io.clear:=start

    val pilots=withReset(!localUp || start || stop){Module(new StreamFifo(245,4))}
    pilots.io.in.valid:=pilot;pilots.io.in.bits:=Cat(length(4,0),seq,payload)
    val radioTx=withReset(!localUp || start || stop){Module(new StreamUartTx(114,2,7))}
    val radioRx=withReset(!localUp || start || stop){Module(new StreamUartRx(114))}
    crsfTx:=radioTx.io.line;radioRx.io.line:=crsfSense
    val sending=RegInit(false.B);val drain=RegInit(0.U(9.W))
    val octets=RegInit(0.U(208.W));val ri=RegInit(0.U(5.W));val tag=RegInit(0.U(32.W))
    val radioLength=RegInit(26.U(5.W))
    val rcStart=RegInit(0.U(32.W));val capture=RegInit(0.U(208.W));val riObs=RegInit(0.U(5.W))
    radioTx.io.in.valid:=sending;radioTx.io.in.bits:=octets(7,0)
    when(drain=/=0.U){drain:=drain-1.U}
    when(pilots.io.out.fire){
      octets:=pilots.io.out.bits(207,0);tag:=pilots.io.out.bits(239,208)
      radioLength:=pilots.io.out.bits(244,240)
      ri:=0.U;riObs:=0.U;sending:=true.B;rcStart:=us
    }
    when(radioTx.io.in.fire){
      octets:=octets>>8;ri:=ri+1.U
      when(ri===radioLength-1.U){sending:=false.B}
    }
    // The final stop bit and independent receiver observation must finish
    // before publishing a subsequent tag (a byte takes 1140 raw clocks).
    val awaitingMonitor=RegInit(false.B)
    when(pilots.io.out.fire){awaitingMonitor:=true.B}
    pilots.io.out.ready:= !sending && !awaitingMonitor && drain===0.U
    val rcDone=radioRx.io.valid && riObs===radioLength-1.U && awaitingMonitor
    val rcTimeout=awaitingMonitor && (us-rcStart)>=2000.U
    val observedBytes=Wire(Vec(26,UInt(8.W)))
    observedBytes:=capture.asTypeOf(Vec(26,UInt(8.W)))
    when(riObs<26.U){observedBytes(riObs):=radioRx.io.data}
    val nextCapture=observedBytes.asUInt
    when(radioRx.io.valid){capture:=nextCapture;riObs:=riObs+1.U}
    when(rcDone || rcTimeout){awaitingMonitor:=false.B;drain:=128.U}
    when(start || stop){sending:=false.B;awaitingMonitor:=false.B;drain:=0.U}

    val reply=RegNext(start || go || stop || poll,false.B)
    val ack=RegEnable(seq,start || go || stop || poll)
    val ticks=RegInit(0.U(32.W));val released=RegInit(0.U(32.W));val reads=RegInit(0.U(32.W))
    val missed=RegInit(0.U(32.W));val old=RegInit(0.U(32.W));val bad=RegInit(0.U(32.W))
    val dropped=RegInit(0.U(32.W));val rcSeen=RegInit(0.U(32.W));val sticky=RegInit(0.U(16.W))
    val unread=tick && pending && !(bmi.io.got && bmi.io.sequence===active(127,96))
    val badFrame=rxError || (valid && !allowed && !startRequest)
    val oversize=put && !samples.io.in.ready
    val radioFull=pilot && !pilots.io.in.ready
    val badGo=go && (!samples.io.out.valid || running)
    val lost=Wire(UInt(3.W))
    val faults=Cat(0.U(8.W),badGo,radioRx.io.error || rcTimeout,bmi.io.error,lost.orR,radioFull,oversize,badFrame,false.B)
    sticky:=sticky | faults
    when(tick){ticks:=ticks+1.U}; when(samples.io.out.fire){released:=released+1.U}
    when(bmi.io.got){reads:=reads+1.U};when(tick && !samples.io.out.valid){missed:=missed+1.U}
    when(unread){old:=old+1.U};when(badFrame){bad:=bad+1.U};when(lost.orR){dropped:=dropped+lost}
    when(rcDone){rcSeen:=rcSeen+1.U}
    when(start){ticks:=0.U;released:=0.U;reads:=0.U;missed:=0.U;old:=0.U;bad:=0.U;dropped:=0.U;rcSeen:=0.U;sticky:=0.U}
    val events=Wire(Vec(eventCount,Valid(new StreamEvent)))
    def event(i:Int, pulse:Bool, kind:Int, seq:UInt, bytes:Seq[UInt]): Unit={
      events(i).valid:=pulse;events(i).bits.kind:=kind.U;events(i).bits.length:=bytes.size.U
      events(i).bits.sequence:=seq;events(i).bits.payload:=StreamBytes.pack(bytes)
    }
    import StreamBytes.le
    event(0,reply,0x81,ack,le(us,4)++le(7.U,2)++le(500.U,2)++le(samples.io.count,2)++
      le(sticky | running.asUInt,2)++Seq(ticks,released,reads,missed,old,bad,dropped,rcSeen).flatMap(v=>le(v,4)))
    event(1,bmi.io.got,0x82,bmi.io.sequence,le(bmi.io.started,4)++le(bmi.io.duration,2)++le(bmi.io.raw,12)++le(samples.io.count,1))
    events(2):=pwm.io.event
    event(3,rcDone,0x84,tag,le(rcStart,4)++le(nextCapture,26))
    events(3).bits.length:=radioLength+&4.U
    extraEvent.foreach(e => events(4) := e)
    val tx=Module(new StreamTransmitter);tx.io.session:=session;serialOut:=tx.io.line
    val requests=Wire(Vec(eventCount,Bool()))
    val slots=Reg(Vec(eventCount,new StreamEvent));val occupied=RegInit(0.U(eventCount.W))
    val index=PriorityEncoder(occupied);val pop=Wire(UInt(eventCount.W))
    val onNetwork = owner.getOrElse(false.B)
    tx.io.event.valid:=occupied.orR && !onNetwork; tx.io.event.bits:=slots(index)
    val networkSent = ethernet.map { port =>
      val netTx = Module(new StreamTransmitter(network = true))
      netTx.io.session := session
      netTx.io.event.valid := occupied.orR && onNetwork
      netTx.io.event.bits := slots(index)
      port.tx <> netTx.bytes.get
      netTx.io.event.fire
    }.getOrElse(false.B)
    pop:=Mux(tx.io.event.fire || networkSent,UIntToOH(index,eventCount),0.U)
    for(i<-0 until eventCount){
      requests(i):=events(i).valid
      when(events(i).valid && (!occupied(i) || pop(i))){slots(i):=events(i).bits}
    }
    lost:=PopCount(requests.asUInt & occupied & ~pop)
    occupied:=(occupied & ~pop) | requests.asUInt
    when(start){occupied:=0.U}
  }
}

object EmitStreamBench extends App {
  require(args.length==1)
  ChiselStage.emitSystemVerilogFile(new StreamBench,Array("--target-dir",args(0)),
    Array("--disable-all-randomization","--strip-debug-info"))
}
object EmitStreamFormal extends App {
  require(args.length==1)
  for((name,fault)<-Seq(("normal",false),("corrupt",true))){
    ChiselStage.emitSystemVerilogFile(chisel3.layer.elideBlocks(new StreamFifo(8,16,true,fault)),
      Array("--target-dir",s"${args(0)}/$name"),Array("--disable-all-randomization","--strip-debug-info","--verification-flavor=immediate"))
  }
}
