"""Nexys Video RGMII-ID clocking, RTL8211E MDIO setup, and clean CDC for LiteEth."""
from migen import (
    Case, ClockDomain, ClockDomainsRenamer, FSM, If, Instance,
    ModuleTransformer, NextState, NextValue, Signal, TSTriple,
)
from migen.genlib.cdc import MultiReg
from migen.genlib.resetsync import AsyncResetSynchronizer
from litex.gen import LiteXModule
from liteeth.phy.parallel.rgmii.s7 import LiteEthPHYRGMIIRX, LiteEthPHYRGMIITX
from liteeth.mac.core import LiteEthMACCDC


# RTL8211E hidden extension page 0xa4, reg 0x1c delay override bits
# (Linux drivers/net/phy/realtek.c commit f81dadbcf7fd):
#   bit 13: RTL8211E_CTRL_DELAY (force delay control by bits 12:11)
#   bit 12: RTL8211E_TX_DELAY   (2 ns internal TXC delay)
#   bit 11: RTL8211E_RX_DELAY   (2 ns internal RXC delay)
RTL8211E_PHYAD = 1
RTL8211E_PHYID1_REG = 0x02
RTL8211E_PHYID1_OUI = 0x001C
RTL8211E_PAGE_SELECT = 0x1F
RTL8211E_EXT_PAGE_SELECT = 0x1E
RTL8211E_EXT_DELAY_REG = 0x1C
RTL8211E_RGMII_ID_BITS = 0x3800


class RegisterFifoReset(ModuleTransformer):
    """Launch the combined reset from one FF before the upstream two-FF CDC."""
    def __init__(self, source_domain):
        self.source_domain = source_domain

    def transform_fragment(self, cdc, fragment):
        crossing, = [s for s in fragment.specials
                     if isinstance(s, MultiReg) and s.o is cdc.ext_rst_to]
        launch = Signal(name=f"{self.source_domain}_fifo_reset_launch", reset=1, reset_less=True)
        launch.attr.add(("dont_touch", "true"))
        fragment.sync.setdefault(self.source_domain, []).append(launch.eq(crossing.i))
        crossing.i = launch


def register_fifo_resets(core):
    for path, source in ((core.tx_datapath, "sys"), (core.rx_datapath, "eth_rx")):
        cdc, = [stage for stage in path.pipeline if isinstance(stage, LiteEthMACCDC)]
        RegisterFifoReset(source)(cdc)


class BindIddrClock(ModuleTransformer):
    """Clock LiteEthPHYRGMIIRX IDDR primitives from the regional BUFIO domain."""
    def __init__(self, io_clock):
        self.io_clock = io_clock

    def transform_fragment(self, rx, fragment):
        found = 0
        for special in fragment.specials:
            if isinstance(special, Instance) and special.of == "IDDR":
                for item in special.items:
                    if isinstance(item, Instance.Input) and item.name == "C":
                        item.expr = self.io_clock
                        found += 1
        if found != 5:
            raise ValueError(f"expected 5 RGMII IDDR cells, rebound {found}")


class Rtl8211eMdioInit(LiteXModule):
    """Release PHY reset, enable RTL8211E 2 ns RX/TX delays via MDIO, verify readback."""
    def __init__(self, rst_n, mdio_pads, phyad=RTL8211E_PHYAD,
                 reset_cycles=960000, wait_cycles=2880000, retry_cycles=480000,
                 mdc_half_cycles=24, instantiate_buffers=True):
        self.ready = Signal()
        self.retries = Signal(8)
        self.last_read = Signal(16)

        mdc_out = Signal()
        mdio_o = Signal(reset=1)
        mdio_oe = Signal()
        mdio_i = Signal()
        mdio_sync = Signal(reset=1)
        rst_n_reg = Signal()

        if instantiate_buffers:
            self.specials += [
                Instance("OBUF", i_I=mdc_out, o_O=mdio_pads.mdc),
                Instance("IOBUF", i_I=mdio_o, i_T=~mdio_oe, o_O=mdio_i, io_IO=mdio_pads.mdio),
                MultiReg(mdio_i, mdio_sync, odomain="sys", reset=1),
            ]
        else:
            self.comb += [
                mdio_pads.mdc.eq(mdc_out),
                mdio_pads.mdio_o.eq(mdio_o),
                mdio_pads.mdio_oe.eq(mdio_oe),
                mdio_i.eq(mdio_pads.mdio_i),
                mdio_sync.eq(mdio_i),
            ]
        self.comb += rst_n.eq(rst_n_reg)

        max_timer = max(reset_cycles, wait_cycles, retry_cycles, 4)
        timer = Signal(max=max_timer)
        div = Signal(max=max(mdc_half_cycles, 2))
        bit_index = Signal(7)
        tx_shift = Signal(32)
        rx_shift = Signal(16)
        is_read = Signal()
        step = Signal(4)
        reg1c_saved = Signal(16)

        # Clause 22 transaction: 32 preamble 1-bits (bits 0..31) + 32 frame bits (bits 32..63)
        # Frame[31:0] = {ST(2'b01), OP(2'b01 write / 2'b10 read), PHYAD(5), REGAD(5), TA(2'b10), DATA(16)}
        def frame(op, reg, data=0):
            return (0b01 << 30) | (op << 28) | ((phyad & 0x1F) << 23) | ((reg & 0x1F) << 18) | (0b10 << 16) | (data & 0xFFFF)

        fsm = FSM(reset_state="HOLD_RESET")
        self.submodules += fsm

        fsm.act("HOLD_RESET",
            NextValue(rst_n_reg, 0),
            NextValue(self.ready, 0),
            NextValue(mdc_out, 0),
            NextValue(mdio_oe, 0),
            If(timer == reset_cycles - 1,
                NextValue(timer, 0),
                NextValue(rst_n_reg, 1),
                NextState("WAIT_PHY"),
            ).Else(
                NextValue(timer, timer + 1),
            ),
        )
        fsm.act("WAIT_PHY",
            NextValue(mdc_out, 0),
            NextValue(mdio_oe, 0),
            If(timer == wait_cycles - 1,
                NextValue(timer, 0),
                NextValue(step, 0),
                NextState("LOAD_STEP"),
            ).Else(
                NextValue(timer, timer + 1),
            ),
        )
        fsm.act("LOAD_STEP",
            NextValue(div, 0),
            NextValue(bit_index, 0),
            NextValue(mdc_out, 0),
            NextValue(rx_shift, 0),
            Case(step, {
                0: [  # Ensure standard page 0 before probing PHYID1 (also resets page on retry)
                    NextValue(is_read, 0),
                    NextValue(tx_shift, frame(0b01, RTL8211E_PAGE_SELECT, 0x0000)),
                    NextState("SHIFT_LOW"),
                ],
                1: [  # Read PHYID1 (Page 0, Reg 0x02) and verify Realtek OUI 0x001C
                    NextValue(is_read, 1),
                    NextValue(tx_shift, frame(0b10, RTL8211E_PHYID1_REG, 0)),
                    NextState("SHIFT_LOW"),
                ],
                2: [  # Write page select = 0x0007
                    NextValue(is_read, 0),
                    NextValue(tx_shift, frame(0b01, RTL8211E_PAGE_SELECT, 0x0007)),
                    NextState("SHIFT_LOW"),
                ],
                3: [  # Write extension page select = 0x00a4
                    NextValue(is_read, 0),
                    NextValue(tx_shift, frame(0b01, RTL8211E_EXT_PAGE_SELECT, 0x00A4)),
                    NextState("SHIFT_LOW"),
                ],
                4: [  # Read reg 0x1c to preserve reserved bits
                    NextValue(is_read, 1),
                    NextValue(tx_shift, frame(0b10, RTL8211E_EXT_DELAY_REG, 0)),
                    NextState("SHIFT_LOW"),
                ],
                5: [  # Write reg 0x1c with CTRL_DELAY | TX_DELAY | RX_DELAY set
                    NextValue(is_read, 0),
                    NextValue(tx_shift, frame(0b01, RTL8211E_EXT_DELAY_REG, 0) | (reg1c_saved | RTL8211E_RGMII_ID_BITS)),
                    NextState("SHIFT_LOW"),
                ],
                6: [  # Read back reg 0x1c to verify PHY accepted RGMII-ID bits
                    NextValue(is_read, 1),
                    NextValue(tx_shift, frame(0b10, RTL8211E_EXT_DELAY_REG, 0)),
                    NextState("SHIFT_LOW"),
                ],
                7: [  # Restore standard page 0
                    NextValue(is_read, 0),
                    NextValue(tx_shift, frame(0b01, RTL8211E_PAGE_SELECT, 0x0000)),
                    NextState("SHIFT_LOW"),
                ],
                8: [  # Verify page 0 is active and commit trailing clocks via PHYID1 read
                    NextValue(is_read, 1),
                    NextValue(tx_shift, frame(0b10, RTL8211E_PHYID1_REG, 0)),
                    NextState("SHIFT_LOW"),
                ],
                "default": [
                    NextValue(mdio_oe, 0),
                    NextValue(mdc_out, 0),
                    NextValue(self.ready, 1),
                    NextState("DONE"),
                ],
            }),
        )
        # Drive MDIO while MDC is low (first half-period), then clock high and sample.
        # Append 2 trailing high-Z IDLE MDC cycles (bits 64..65) after every frame so
        # RTL8211E commits the preceding register write cleanly even when MDC stops.
        fsm.act("SHIFT_LOW",
            NextValue(mdc_out, 0),
            If(bit_index < 32,
                NextValue(mdio_oe, 1),
                NextValue(mdio_o, 1),
            ).Elif((bit_index >= 64) | (is_read & (bit_index >= 46)),
                NextValue(mdio_oe, 0),
                NextValue(mdio_o, 1),
            ).Else(
                NextValue(mdio_oe, 1),
                NextValue(mdio_o, tx_shift[31]),
            ),
            If(div == mdc_half_cycles - 1,
                NextValue(div, 0),
                NextValue(mdc_out, 1),
                # Per IEEE 802.3 Clause 22, the PHY updates MDIO after MDC rises;
                # sample the synchronized line right as MDC rises for bit 48..63.
                If(is_read & (bit_index >= 48) & (bit_index < 64),
                    NextValue(rx_shift, (rx_shift << 1) | mdio_sync),
                ),
                NextState("SHIFT_HIGH"),
            ).Else(
                NextValue(div, div + 1),
            ),
        )
        fsm.act("SHIFT_HIGH",
            NextValue(mdc_out, 1),
            If(div == mdc_half_cycles - 1,
                NextValue(div, 0),
                NextValue(mdc_out, 0),
                If((bit_index >= 32) & (bit_index < 64),
                    NextValue(tx_shift, tx_shift << 1),
                ),
                If(bit_index == 65,
                    NextValue(mdio_oe, 0),
                    NextState("POST_STEP"),
                ).Else(
                    NextValue(bit_index, bit_index + 1),
                    NextState("SHIFT_LOW"),
                ),
            ).Else(
                NextValue(div, div + 1),
            ),
        )
        fsm.act("POST_STEP",
            NextValue(mdc_out, 0),
            NextValue(mdio_oe, 0),
            If((step == 1) | (step == 8),
                NextValue(self.last_read, rx_shift),
                If(rx_shift == RTL8211E_PHYID1_OUI,
                    NextValue(step, step + 1),
                    NextState("LOAD_STEP"),
                ).Else(
                    NextValue(self.retries, self.retries + 1),
                    NextValue(timer, 0),
                    NextState("RETRY_WAIT"),
                ),
            ).Elif(step == 4,
                NextValue(self.last_read, rx_shift),
                If(rx_shift != 0xFFFF,
                    NextValue(reg1c_saved, rx_shift),
                    NextValue(step, 5),
                    NextState("LOAD_STEP"),
                ).Else(
                    NextValue(self.retries, self.retries + 1),
                    NextValue(timer, 0),
                    NextState("RETRY_WAIT"),
                ),
            ).Elif(step == 6,
                NextValue(self.last_read, rx_shift),
                If((rx_shift != 0xFFFF) & ((rx_shift & RTL8211E_RGMII_ID_BITS) == RTL8211E_RGMII_ID_BITS),
                    NextValue(step, 7),
                    NextState("LOAD_STEP"),
                ).Else(
                    NextValue(self.retries, self.retries + 1),
                    NextValue(timer, 0),
                    NextState("RETRY_WAIT"),
                ),
            ).Else(
                NextValue(step, step + 1),
                NextState("LOAD_STEP"),
            ),
        )
        fsm.act("RETRY_WAIT",
            NextValue(mdc_out, 0),
            NextValue(mdio_oe, 0),
            If(timer == retry_cycles - 1,
                NextValue(timer, 0),
                NextValue(step, 0),
                NextState("LOAD_STEP"),
            ).Else(
                NextValue(timer, timer + 1),
            ),
        )
        fsm.act("DONE",
            NextValue(mdc_out, 0),
            NextValue(mdio_oe, 0),
            NextValue(self.ready, 1),
        )


class PllLockWatchdog(LiteXModule):
    """Hold PLLE2 in reset until enabled, and pulse reset if LOCKED stays low.

    Per Xilinx UG472, PLLE2_BASE must be reset after its CLKIN stops or changes
    frequency (e.g., during 1000BASE-T auto-negotiation after PHY reset or after
    an Ethernet cable unplug/replug).
    """
    def __init__(self, enable, locked, lock_timeout_cycles=240000, pulse_cycles=480,
                 sync_locked=True):
        self.pll_rst = Signal(reset=1)
        self.reset_pulses = Signal(8)

        locked_sync = Signal()
        if sync_locked:
            self.specials += MultiReg(locked, locked_sync, odomain="sys", reset=0)
        else:
            self.comb += locked_sync.eq(locked)

        max_timer = max(lock_timeout_cycles, pulse_cycles, 4)
        timer = Signal(max=max_timer)
        fsm = FSM(reset_state="HOLD")
        self.submodules += fsm

        fsm.act("HOLD",
            NextValue(self.pll_rst, 1),
            NextValue(timer, 0),
            If(enable,
                NextValue(self.pll_rst, 0),
                NextState("WAIT_LOCK"),
            ),
        )
        fsm.act("WAIT_LOCK",
            If(~enable,
                NextValue(self.pll_rst, 1),
                NextValue(timer, 0),
                NextState("HOLD"),
            ).Elif(locked_sync,
                NextValue(self.pll_rst, 0),
                NextValue(timer, 0),
            ).Elif(timer == lock_timeout_cycles - 1,
                NextValue(self.pll_rst, 1),
                NextValue(timer, 0),
                NextValue(self.reset_pulses, self.reset_pulses + 1),
                NextState("PULSE_RST"),
            ).Else(
                NextValue(self.pll_rst, 0),
                NextValue(timer, timer + 1),
            ),
        )
        fsm.act("PULSE_RST",
            NextValue(self.pll_rst, 1),
            If(~enable,
                NextValue(timer, 0),
                NextState("HOLD"),
            ).Elif(timer == pulse_cycles - 1,
                NextValue(self.pll_rst, 0),
                NextValue(timer, 0),
                NextState("WAIT_LOCK"),
            ).Else(
                NextValue(timer, timer + 1),
            ),
        )


class NexysRGMII(LiteXModule):
    dw = 8
    tx_clk_freq = rx_clk_freq = 125e6

    def __init__(self, clocks, pads, mdio_pads):
        self.cd_eth_rx = ClockDomain("eth_rx")
        self.cd_eth_tx = ClockDomain("eth_tx")
        self.cd_eth_rx_io = ClockDomain("eth_rx_io", reset_less=True)

        self.mdio_init = Rtl8211eMdioInit(pads.rst_n, mdio_pads)

        pad_clock, feedback, locked = (Signal() for _ in range(3))
        tx, rx, forwarded_ddr = (Signal() for _ in range(3))
        self.pll_watchdog = PllLockWatchdog(self.mdio_init.ready, locked)
        self.specials += [
            Instance("IBUF", i_I=clocks.rx, o_O=pad_clock),
            Instance("BUFIO", name="rgmii_rx_bufio", i_I=pad_clock, o_O=self.cd_eth_rx_io.clk),
            # Direct CLKFBOUT->CLKFBIN (INTERNAL compensation) keeps PLL phase
            # predictable while CLKOUT1 at 225 deg aligns the fabric BUFG clock
            # cleanly after the BUFIO IDDR capture clock across Slow and Fast corners.
            Instance("PLLE2_BASE", name="rgmii_pll",
                p_CLKIN1_PERIOD=8.0, p_DIVCLK_DIVIDE=1, p_CLKFBOUT_MULT=8,
                p_CLKOUT0_DIVIDE=8, p_CLKOUT0_PHASE=0.0,
                p_CLKOUT1_DIVIDE=8, p_CLKOUT1_PHASE=225.0,
                i_CLKIN1=pad_clock, i_CLKFBIN=feedback, o_CLKFBOUT=feedback,
                i_RST=self.pll_watchdog.pll_rst, i_PWRDWN=0, o_LOCKED=locked,
                o_CLKOUT0=tx, o_CLKOUT1=rx),
            Instance("BUFG", i_I=tx, o_O=self.cd_eth_tx.clk),
            Instance("BUFG", i_I=rx, o_O=self.cd_eth_rx.clk),
            # TXDLY=1 on the RTL8211E adds the 2 ns internal TXC shift, so TXC
            # and TXD/TX_CTL share the exact same BUFG clock and exit edge-aligned.
            Instance("ODDR", p_DDR_CLK_EDGE="SAME_EDGE", i_C=self.cd_eth_tx.clk,
                i_CE=1, i_S=0, i_R=0, i_D1=1, i_D2=0, o_Q=forwarded_ddr),
            Instance("OBUF", i_I=forwarded_ddr, o_O=clocks.tx),
            AsyncResetSynchronizer(self.cd_eth_rx, ~locked),
            AsyncResetSynchronizer(self.cd_eth_tx, ~locked),
        ]
        self.tx = ClockDomainsRenamer("eth_tx")(LiteEthPHYRGMIITX(pads))
        # RXDLY=1 delivers center-aligned RXC (TsetupT/TholdT >= 1.2 ns); 12 IDELAYE2
        # taps (~937.5 ps @ 200 MHz) center data in the regional BUFIO capture eye.
        self.rx = ClockDomainsRenamer("eth_rx")(LiteEthPHYRGMIIRX(pads, rx_delay=0.9375e-9))
        BindIddrClock(self.cd_eth_rx_io.clk)(self.rx)
        self.sink, self.source = self.tx.sink, self.rx.source
