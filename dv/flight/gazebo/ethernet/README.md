# Nexys Ethernet bench transport

The RJ45 jack connects to the board's RTL8211E PHY. The MAC, ARP, IPv4,
UDP, MDIO delay initializer (`MDC` on `AA16`, `MDIO` on `Y16`), and packet
buffers live in FPGA fabric outside `chip_core`. After reset release the MDIO
sequencer enables RTL8211E internal 2 ns RX/TX delays (`RGMII-ID`, Extension
Page `0xa4`, Reg `0x1c` bits `[13:11]`), verifies readback, and restores Page 0
before releasing the Ethernet clock PLL. The fixture presents BMI270
transactions and CRSF frames at the existing SPI and UART pins and observes
nine PWM pins.
[Digilent board manual, Ethernet PHY](https://digilent.com/reference/_media/reference/programmable-logic/nexys-video/nexysvideo_rm.pdf#page=11)

The bench carries one existing CRC-16 fixture frame per unicast UDP datagram.
The PC and board use port 45247 on a dedicated gigabit link. The endpoint
has a build-time peer IPv4 address. Its streaming side runs on the same
48 MHz clock as the fixture. Reset discards an incomplete frame. The final
CRC byte must coincide with the end of its datagram. Each observation ends
one datagram, including when the network applies backpressure.

J13 loads the application, verifies flash readback, and remains available as a
debug flight transport via the fixture's UART/Ethernet MUX. A successful serial
BOOT grants one Ethernet START for the following session number; a serial START
switches the MUX back to UART. STOP consumes the flight session. The receiver
discards duplicate or older IMU and pilot sequence numbers. A network packet
has no flash command path. The firmware still handles sensor and receiver loss.
All nine PWM captures return to Gazebo.

## Reproduce the bench

Use the pinned Deadhorse Linux tool environment for fixture tests and IP
generation. The emitter fetches the three pinned upstream checkouts under
`build/`. LiteX's Python imports also require packaging, colorama and pyserial.
Point `PYTHONPATH` at their installation if using a separate build-local
package directory. Select two free addresses on the dedicated Ethernet link.
The example assumes the workstation already owns 192.168.254.1 on that link.

```sh
python3 -B dv/flight/gazebo/check_reload_fixture.py build/flight/F07/eth-fixture --ethernet
python3 -B dv/flight/gazebo/ethernet/emit.py --deps build/flight/F07/eth-ip --output build/flight/F07/eth-endpoint --board 192.168.254.2 --peer 192.168.254.1
```

Run the board build on the Vivado workstation. It checks the qualified base,
compares functional exports of the full production core and requires the
existing routed qualification and pin checks before publishing a release.
All firmware uploads continue to use the physical UART. The flight capture
keeps the historic `uart.wire` filename for replay compatibility; its transport
metadata identifies UDP and each receive record preserves a datagram.

```powershell
py -B dv/flight/gazebo/ethernet/build.py --base-bit build/flight/F01/unified-guided02-release/nexys-video.bit --guide-bit build/flight/F07/reload-board01/flight-bench.bit --endpoint build/flight/F07/eth-endpoint --proof build/flight/F07/eth-fixture/result.json --output build/flight/F07/eth-board
```

On a qualified and programmed Ethernet build, `realtime.py` automatically
defaults to the release's Ethernet UDP endpoint when given that build's
`--bench-release` (using `--port` for J13 flash load/boot). Pass
`--transport uart` to run live flight I/O over the J13 UART debug path on the
same bitstream, or `--ethernet udp://<board>:45247` to assert a specific
endpoint. First run the headless scripted flight, verify its external SPI, CRSF
and PWM evidence and test cable loss before a pilot session.
