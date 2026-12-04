# Nexys streaming peripheral fixture

The streaming image uses the existing JTAG and J13 USB-UART cables. Its external FPGA logic owns USB-UART RX/TX. Application inputs enter the production MCU through the BMI270 SPI MISO pin and UART1 RX. Nine MCU output buffers provide the data and output-enable signals used to measure PWM. The configuration receipt identifies the routed hardware and its pin audit. Each upload has a separate receipt for the application bytes and their full readback. The host modules use `stream_wire.py` for framing.

| Direction | Physical route |
| --- | --- |
| Host serial | J13 V18 input and AA19 output in 921600 8N1. The MCU UART0 receiver stays idle. |
| BMI270 | The peer monitors the chip-select, MOSI and SCLK output data and enables, and drives MCU input 9. WHOAMI is available at boot. STATUS reports a fresh externally supplied six-axis record. A complete 16-byte mode-0 burst consumes it and captures the twelve MISO axis bytes. |
| CRSF | The host supplies complete radio frames. The fixture serializes them at 420000 baud, noninverted 8N1, into MCU input 7, UART1 RX. A second receiver observes that net and reports its actual bytes. UART1 normally connects to the FMC H22 pin. The bench connection is inside the FPGA, outside the MCU. |
| Actuators | The fixture observes `I` and `T` of MCU output buffers 25–33. It measures the time of rising and falling edges. These are digital boundary observations. |

## Wire format

Every packet starts with ASCII `D2`, followed by u8 type, u8 payload length, u16 session, u32 sequence, payload, and u16 CRC. Multibyte fields are little endian. CRC-16/CCITT-FALSE uses polynomial 0x1021, seed 0xffff, with type through payload included. The 32-bit microsecond clock wraps. Subtract timestamps modulo 2^32. Sessions must be nonzero. The application consumes sensor records on its own timer and peripheral DMA.

| Type | Payload in transmitted order |
| --- | --- |
| 01 START | Empty. Clears session state, including FIFO and error counters. Echoes the host command sequence in a status record. |
| 02 GO | Empty. Enables the 500 Hz release clock with at least one queued sample. |
| 03 STOP | Empty. Stops release and the modeled radio transmitter, empties queues and reports counters. |
| 04 STATUS | Empty. Returns current status without changing the queues. |
| 05 IMU | u32 simulation tick, u32 applied PWM sequence, six i16 raw axes in accel XYZ then gyro XYZ order. The frame sequence follows the axes through the fixture. The host's wire record preserves the simulation tick and PWM association. |
| 06 PILOT | 4–26 raw CRSF bytes including address, length, type and radio CRC. The ordinary packed 16-channel message is 26 bytes. The fixture passes through malformed radio content for negative tests. |
| 81 STATUS reply | u32 fixture time, u16 capability mask (7), u16 frequency (500 Hz), u16 input FIFO depth, u16 flags, then eight u32 counters for ticks, releases, reads, missed inputs, unread prior samples, bad frames, dropped uplink events and observed radio frames. |
| 82 SPI read | u32 CS start time, u16 CS duration in microseconds, 12 observed MISO bytes, u8 input FIFO depth. Sequence identifies the consumed IMU sample. |
| 83 PWM | u32 reference rise time, u32 last observed IMU sequence at reference, u16 current OE mask, u16 valid mask, then nine triples of u16 width, u16 period and i8 relative rise in microseconds. Invalid channels report zero for all three values. Fully disabled outputs generate status frames with zero masks. |
| 84 radio observation | u32 UART1 launch time followed by 4–26 independently decoded bytes. Sequence identifies the host pilot frame. |

## Reloading the simulated flash

After FPGA configuration, the fixture holds the MCU in cold reset. The host establishes an idle session with START. A normal START received during a running simulation leaves it running. An explicit forced takeover uses START sequence `0x52535421`. This stops the simulation on the selected serial port before the host can query its fixture ID. The uploader checks the ID before writing flash or booting the MCU. Changing sessions cancels ownership of an unfinished upload. A completed installation survives MCU resets while this FPGA configuration remains powered.

| Type (hex) | Request or response |
| --- | --- |
| 10 INFO | Empty. Reports progress, current CRC and MCU reset state. |
| 11 BEGIN | Empty. Holds the MCU in cold reset and starts a new image at block zero. |
| 12 WRITE | Sixteen consecutive image bytes. Sequence is the block index, starting at zero. Acknowledge each block before sending the next one. |
| 13 READ | Empty. Sequence selects a completed 16-byte block. Returns the bytes from flash backing RAM. |
| 14 BOOT | Little-endian u32 IEEE CRC-32 of the complete 65,536-byte image. A complete installation and matching CRC release cold reset. The ROM then validates its directory, application and lite image. |
| 15 IDENT | Empty. Returns the 16-byte fixture design identifier from its qualification. |
| 85 loader reply | Echoed command u8, status u8, reset held u8, reserved zero u8, next block u32, prefix CRC-32 u32. Successful READ and IDENT append 16 bytes. Status 0 means success, 1 means running, 2 means wrong index or state, and 3 means incorrect image CRC. |

The host reads back every block and compares its SHA-256 with the supplied file before requesting BOOT. It saves and replays the wire exchange for each receipt. BOOT acknowledges reset release. A program-specific UART or pin observation establishes that the application ran. The bench device supplies the aligned single-lane SPI reads used by the boot ROM. Testing in-application NOR programming, erase and quad-mode commands requires a flash peer supporting those commands.

Start a fresh epoch, send disarmed or neutral radio frames, prefill the 16-entry IMU FIFO with individually identified host samples, then send GO. WHOAMI and the radio path work before GO. The nominal 2 ms pacer reads one input at a time. Missing input clears fresh status and increments its counter. A sample left unread at the following release increments a separate counter. The peer freezes one complete burst at chip-select assertion. The pilot FIFO holds four frames and sends each once. There is no radio keep-alive when the host stops sending.

Status flag bit 0 is the running level. Bits 1–7 latch malformed host frame or wrong session, full IMU FIFO, full radio FIFO, lost uplink event, incomplete or stale SPI burst, radio framing/observation timeout, and rejected GO, respectively. The status snapshot follows command acceptance. Frame sequences, rate counters, FIFO depth and signed modular timestamps distinguish transport stalls from MCU service delays. A last-observed IMU sequence alone cannot identify the specific control update responsible for a pulse. Apply independent expected waveforms and sign-changing commands when validating controller behavior.

## Verification

The estimated serial budget at 100 pilot updates/s and 10 status polls/s is 19,920 B/s downlink and 37,510 B/s uplink. Downlink uses (500 × 32 + 100 × 38 + 10 × 12) bytes/s. Uplink uses (500 × 31 + 250 × 69 + 100 × 42 + 10 × 56) bytes/s. Each direction has 92,160 B/s nominal capacity in 921600 8N1. A full 16-sample FIFO covers 32 ms at 500 Hz. Actual host scheduling gaps, sample misses and unread counts are recorded separately.

The fixture synchronizes board power-up through two 48 MHz registers before releasing its queues and link state. Dropping board power-up discards both queues. A new session starts disarmed and must receive fresh host samples before GO.

Run `python tools/env/run.py run -- python3 -B dv/flight/gazebo/check_fixture.py build/flight/F07/stream-check-new --stream` in a fresh output directory. The Verilator test drives serial waveforms, consumes the SPI response at rising edges, and decodes the returned PWM and radio records independently. It exercises a 4 MHz peer test clock. The MCU SPI clock and request-to-DMA deadline require separate measurements on that MCU image. The Python decoder must accept arbitrary chunk boundaries in the recorded FPGA-model output.

The FIFO proof assumes reset at startup and permits arbitrary host pushes and peripheral backpressure after that. Four properties cover occupancy, pointer arithmetic and validity/data stability while stalled. Both full-FIFO simultaneous exchange and rejection are covered. Holding the read pointer on a dequeue must fail. Pin-level tests independently check sample ordering, CRC corruption, a disconnected radio observation, missing/replayed data, partial output enables and the swapped-channel negative control.

The modeled radio changes the launch point of one production wake path. The streaming physical gate checks the registered UART1 driver and polarity register, their XNOR truth table, both AON synchronizer registers and exclusive first-stage fanout on the routed checkpoint. It times both inputs and the stage-to-stage transfer at minimum and maximum delay. The separate board-phase check establishes the LF edge relationship used by that timing analysis. Only the enumerated physical `CDC-10` row receives this evidence. Negative controls must reject the wrong route, source clock spacing and a negative slack. The route and qualification scripts are hashed before and after the check.
