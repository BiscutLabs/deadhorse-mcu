"""Generate only the Nexys bench's Ethernet endpoint from unmodified, pinned IP."""
import argparse
import hashlib
import ipaddress
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]
REVISIONS = {
    "migen": ("https://git.m-labs.hk/M-Labs/migen.git", "4c2ae8dfeea37f235b52acb8166f12acaaae4f7c"),
    "litex": ("https://github.com/enjoy-digital/litex.git", "9feb39a841f1978a68fe0a26fbdd0f799b3a1cb6"),
    "liteeth": ("https://github.com/enjoy-digital/liteeth.git", "9c0fae3f19bc4d9dbf261fb52d98a32c8236a2e6"),
}


def dependencies(directory):
    for name, (url, revision) in REVISIONS.items():
        path = directory / name
        if not path.exists():
            subprocess.run(["git", "clone", "--no-checkout", url, str(path)], check=True)
            subprocess.run(["git", "-C", str(path), "checkout", "--detach", revision], check=True)
        def git(*args):
            return subprocess.check_output(["git", "-c", f"safe.directory={path}",
                                           "-C", str(path), *args], text=True).strip()
        if git("rev-parse", "HEAD") != revision or git("status", "--porcelain"):
            raise ValueError(f"unexpected {name} checkout in {path}")
        sys.path.insert(0, str(path))


def emit(out, board, peer):
    from migen import ClockDomain, Signal
    from migen.genlib.cdc import MultiReg
    from litex.gen import LiteXModule
    from litex.build.generic_platform import Pins, Subsignal
    from litex.build.xilinx import XilinxPlatform
    from litex.soc.cores.clock import S7PLL, S7IDELAYCTRL
    from liteeth.core import LiteEthUDPIPCore
    from rgmii import NexysRGMII, register_fifo_resets
    from liteeth.frontend.stream import LiteEthUDPStreamer

    platform = XilinxPlatform("xc7a200tsbg484-1", [
        ("clk", 0, Pins(1)), ("up", 0, Pins(1)),
        ("rgmii_clocks", 0, Subsignal("rx", Pins(1)), Subsignal("tx", Pins(1))),
        ("rgmii", 0, *[Subsignal(name, Pins(width)) for name, width in
                       [("rx_ctl", 1), ("rx_data", 4), ("tx_ctl", 1), ("tx_data", 4), ("rst_n", 1)]]),
        ("mdio", 0, Subsignal("mdc", Pins(1)), Subsignal("mdio", Pins(1))),
        ("stream", 0, *[Subsignal(name, Pins(width)) for name, width in
                        [("tx_valid", 1), ("tx_last", 1), ("tx_ready", 1), ("tx_data", 8),
                         ("rx_valid", 1), ("rx_last", 1), ("rx_error", 1), ("rx_data", 8)]]),
    ], toolchain="vivado")
    top = LiteXModule()
    top.cd_sys = ClockDomain("sys")
    top.cd_idelay = ClockDomain("idelay")
    clk, up = platform.request("clk"), platform.request("up")
    ready = Signal()
    top.specials += MultiReg(up, ready, odomain="sys")
    top.comb += [top.cd_sys.clk.eq(clk), top.cd_sys.rst.eq(~ready)]
    top.refpll = S7PLL(speedgrade=-1)
    top.refpll.register_clkin(clk, 48e6)
    top.refpll.create_clkout(top.cd_idelay, 200e6)
    top.idelayctrl = S7IDELAYCTRL(top.cd_idelay)
    top.phy = NexysRGMII(platform.request("rgmii_clocks"), platform.request("rgmii"), platform.request("mdio"))
    top.network = LiteEthUDPIPCore(top.phy, 0x024448494c01, str(board), 48e6,
                                  tx_cdc_depth=128, rx_cdc_depth=128, with_ip_broadcast=False)
    register_fifo_resets(top.network.mac.core)
    top.port = LiteEthUDPStreamer(top.network.udp, str(peer), 45247, data_width=8,
                                 tx_fifo_depth=256, rx_fifo_depth=256, with_broadcast=False)
    pins = platform.request("stream")
    tx, rx = top.port.sink, top.port.source
    top.comb += [tx.valid.eq(pins.tx_valid), tx.data.eq(pins.tx_data), tx.last.eq(pins.tx_last),
                 pins.tx_ready.eq(tx.ready), rx.ready.eq(1), pins.rx_valid.eq(rx.valid),
                 pins.rx_last.eq(rx.last), pins.rx_error.eq(rx.error), pins.rx_data.eq(rx.data)]
    product = platform.get_verilog(top, name="GazeboEthernet")
    rtl = out / "GazeboEthernet.v"
    product.write(str(rtl))
    receipt = dict(board=str(board), peer=str(peer), udp_port=45247, link_mbps=1000,
                   rgmii_mode="rgmii-id",
                   sources={name: revision for name, (_, revision) in REVISIONS.items()},
                   rtl_sha256=hashlib.sha256(rtl.read_bytes()).hexdigest())
    (out / "endpoint.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deps", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--board", type=ipaddress.IPv4Address, required=True)
    parser.add_argument("--peer", type=ipaddress.IPv4Address, required=True)
    args = parser.parse_args()
    for path in (args.deps, args.output):
        path.resolve().relative_to(ROOT / "build")
    args.deps.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=False)
    if args.board == args.peer or any(a.is_multicast or a.is_unspecified or a.is_loopback or
                                      int(a)==0xffffffff for a in (args.board,args.peer)):
        parser.error("the board and PC need distinct unicast addresses")
    dependencies(args.deps.resolve())
    emit(args.output.resolve(), args.board, args.peer)
