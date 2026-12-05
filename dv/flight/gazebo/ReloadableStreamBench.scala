package deadhorse.flight

import chisel3._
import chisel3.util._
import _root_.circt.stage.ChiselStage
import java.nio.file.{Files, Paths}
import java.security.MessageDigest

/** J13 loader for the backing RAM of the existing SPI flash model.
  * One acknowledged request at a time. Upload addresses are 16-byte block indices.
  * The MCU sees a cold reset throughout installation and continues to boot via SPI.
  */
class BenchImageLoader(blocks: Int, fixtureId: BigInt, guardCycles: Int = 96000,
                      verify: Boolean = false, corrupt: Boolean = false) extends Module {
  require(blocks >= 2 && isPow2(blocks) && blocks <= 4096 && guardCycles >= 2)
  val io = IO(new Bundle {
    val request = Input(Bool())
    val newSession = Input(Bool())
    val running = Input(Bool())
    val kind = Input(UInt(8.W))
    val sequence = Input(UInt(32.W))
    val payload = Input(UInt(128.W))
    val address = Output(UInt(14.W))
    val write = Output(Bool())
    val writeData = Output(UInt(32.W))
    val readData = Input(UInt(32.W))
    val holdReset = Output(Bool())
    val event = Valid(new StreamEvent)
  })
  val idle :: beginGuard :: writeBytes :: readAddress :: readWord :: bootGuard :: reply :: Nil = Enum(7)
  val state = RegInit(idle)
  val held = RegInit(true.B)
  val installed = RegInit(false.B)
  val accepting = RegInit(false.B)
  val count = RegInit(0.U(log2Ceil(blocks + 1).W))
  val crc = RegInit("hffffffff".U(32.W))
  val guard = RegInit(0.U(log2Ceil(guardCycles).W))
  val idx = RegInit(0.U(4.W))
  val wordIndex = RegInit(0.U(2.W))
  val sequence = Reg(UInt(32.W))
  val kind = Reg(UInt(8.W))
  val status = Reg(UInt(8.W))
  val bytes = Reg(UInt(128.W))
  val prefix = Reg(UInt(24.W))
  val readback = Reg(Vec(4, UInt(32.W)))
  val byte = bytes(7, 0)
  val complete = count === blocks.U
  val okToWrite = held && accepting && !complete
  io.holdReset := held
  io.address := Cat(sequence(log2Ceil(blocks)-1, 0), Mux(state === writeBytes, idx(3,2), wordIndex))
  io.writeData := Cat(prefix, byte)
  io.write := state === writeBytes && idx(1,0).andR && okToWrite && !io.newSession
  if (corrupt) {
    when(state === idle && io.request && io.kind === 0x12.U) { io.write := true.B }
  }
  val crcNext = (0 until 8).foldLeft(crc ^ byte) { (value, _) =>
    (value >> 1).pad(32) ^ Mux(value(0), "hedb88320".U(32.W), 0.U(32.W))
  }
  val withData = status === 0.U && (kind === 0x13.U || kind === 0x15.U)
  val idBytes = (0 until 16).map(i => ((fixtureId >> (8*(15-i))) & 255).toInt.U(8.W))
  val extra = Mux(kind === 0x15.U, StreamBytes.pack(idBytes), readback.asUInt)
  io.event.valid := state === reply && !io.newSession
  io.event.bits.kind := 0x85.U
  io.event.bits.length := Mux(withData, 28.U, 12.U)
  io.event.bits.sequence := sequence
  io.event.bits.payload := Cat(extra, ~crc, count.pad(32), 0.U(8.W), 0.U(7.W), held, status, kind)

  when(io.newSession) {
    // A later client must start over after an interrupted installation.
    state := idle
    accepting := false.B
  }.elsewhen(state === idle && io.request) {
    kind := io.kind
    sequence := io.sequence
    status := 0.U
    state := reply
    when(io.running && io.kind =/= 0x10.U && io.kind =/= 0x15.U) {
      status := 1.U
    }.otherwise {
      switch(io.kind) {
        is(0x11.U) {
          held := true.B
          installed := false.B
          accepting := false.B
          count := 0.U
          crc := "hffffffff".U
          guard := 0.U
          state := beginGuard
        }
        is(0x12.U) {
          when(okToWrite && io.sequence === count) {
            bytes := io.payload
            idx := 0.U
            state := writeBytes
          }.otherwise { status := 2.U }
        }
        is(0x13.U) {
          when(io.sequence < count) { wordIndex := 0.U; state := readAddress }
            .otherwise { status := 2.U }
        }
        is(0x14.U) {
          when(!complete || !(installed || accepting)) { status := 2.U }
            .elsewhen(io.payload(31,0) =/= ~crc) { status := 3.U }
            .otherwise {
              held := true.B
              guard := 0.U
              state := bootGuard
            }
        }
      }
    }
  }.elsewhen(state === beginGuard || state === bootGuard) {
    guard := guard + 1.U
    when(guard === (guardCycles - 1).U) {
      when(state === beginGuard) { accepting := true.B }
        .otherwise { installed := true.B; accepting := false.B; held := false.B }
      state := reply
    }
  }.elsewhen(state === writeBytes) {
    prefix := Cat(prefix(15,0), byte)
    bytes := bytes >> 8
    crc := crcNext
    idx := idx + 1.U
    when(idx === 15.U) { count := count + 1.U; state := reply }
  }.elsewhen(state === readAddress) {
    state := readWord
  }.elsewhen(state === readWord) {
    readback(wordIndex) := Cat(StreamBytes.le(io.readData, 4))
    wordIndex := wordIndex + 1.U
    state := Mux(wordIndex === 3.U, reply, readAddress)
  }.elsewhen(state === reply) { state := idle }

  if (verify) {
    assert(count <= blocks.U)
    when(io.write) { assert(held && accepting && count < blocks.U && sequence === count) }
    when(state === writeBytes) { assert(held && accepting && count < blocks.U && sequence === count) }
    when(!held) { assert(installed && complete && !accepting) }
    when(installed) { assert(complete) }
    when(state === bootGuard) { assert(held && complete && (installed || accepting)) }
    cover(io.write)
    cover(!held)
  }
}

class ReloadableStreamBench(id: BigInt, network: Boolean = false) extends StreamBench(Some(id), network) {
  override protected def imagePort(rx: StreamReceiver, allowed: Bool, start: Bool,
                                   running: Bool, ready: Bool): Option[ValidIO[StreamEvent]] = {
    val flashCs = IO(Input(Bool())).suggestName("flashCs")
    val flashDisabled = IO(Input(Bool())).suggestName("flashDisabled")
    val flashSclk = IO(Input(Bool())).suggestName("flashSclk")
    val flashMosi = IO(Input(Bool())).suggestName("flashMosi")
    val flashExternalMiso = IO(Input(Bool())).suggestName("flashExternalMiso")
    val flashMiso = IO(Output(Bool())).suggestName("flashMiso")
    val holdReset = IO(Output(Bool())).suggestName("holdReset")
    val loader = Module(new BenchImageLoader(4096, reloadId.get)).suggestName("imageLoader")
    val nor = Module(new BenchNor(reloadable = true)).suggestName("imageNor")
    loader.io.request := allowed && rx.io.kind >= 0x10.U && rx.io.kind <= 0x15.U
    loader.io.newSession := start
    loader.io.running := running
    loader.io.kind := rx.io.kind
    loader.io.sequence := rx.io.sequence
    loader.io.payload := rx.io.payload(127,0)
    holdReset := loader.io.holdReset
    ready := !loader.io.holdReset
    nor.clk := clk
    nor.cs := flashCs
    nor.csDisabled := flashDisabled
    nor.sclk := flashSclk
    nor.mosi := flashMosi
    nor.externalDq1 := flashExternalMiso
    flashMiso := nor.miso
    nor.host.get.address := loader.io.address
    nor.host.get.write := loader.io.write
    nor.host.get.data := loader.io.writeData
    loader.io.readData := nor.host.get.read
    Some(loader.io.event)
  }
}

object EmitReloadableStreamBench extends App {
  require(args.length == 1 || (args.length == 2 && args(1) == "--ethernet"))
  val network = args.length == 2
  val hash = MessageDigest.getInstance("SHA-256")
  Seq("dv/flight/bench/BenchNor.scala", "dv/flight/gazebo/StreamBench.scala",
      "dv/flight/gazebo/ReloadableStreamBench.scala").foreach(p => hash.update(Files.readAllBytes(Paths.get(p))))
  if (network) hash.update("gazebo-ethernet-flight-v1".getBytes("UTF-8"))
  val hex = hash.digest().take(16).map(b => f"${b & 255}%02x").mkString
  ChiselStage.emitSystemVerilogFile(new ReloadableStreamBench(BigInt(hex, 16), network), Array("--target-dir",args(0)),
    Array("--disable-all-randomization","--strip-debug-info"))
  Files.writeString(Paths.get(args(0), "fixture-id.hex"), hex + "\n")
}

object EmitBenchImageFormal extends App {
  require(args.length == 1)
  for ((dir, corrupt) <- Seq(("normal",false), ("corrupt",true))) {
    ChiselStage.emitSystemVerilogFile(chisel3.layer.elideBlocks(
      new BenchImageLoader(2, BigInt(0), 3, verify = true, corrupt = corrupt)),
      Array("--target-dir",s"${args(0)}/$dir"),
      Array("--disable-all-randomization","--strip-debug-info","--verification-flavor=immediate"))
  }
}
