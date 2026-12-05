"""Simulate the RTL8211E MDIO initializer against an independent Clause 22 PHY model."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
DEPS = ROOT / "build/flight/F07/eth-ip"
PACKAGES = ROOT / "build/flight/F07/ethernet-dev/packages"


class MdioInitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (DEPS / "migen").is_dir():
            raise unittest.SkipTest("pinned migen/litex/liteeth checkout not present under build/flight/F07/eth-ip")
        for p in (HERE, DEPS / "liteeth", DEPS / "litex", DEPS / "migen", PACKAGES):
            if p.is_dir() and str(p) not in sys.path:
                sys.path.insert(0, str(p))

    def _run_sim(self, reject_first_readback=False, floating_first_phyid=False):
        from migen import Signal, run_simulation
        from rgmii import Rtl8211eMdioInit

        class Pads:
            def __init__(self):
                self.mdc = Signal()
                self.mdio_o = Signal()
                self.mdio_oe = Signal()
                self.mdio_i = Signal(reset=1)

        rst_n = Signal()
        pads = Pads()
        dut = Rtl8211eMdioInit(
            rst_n, pads, phyad=1,
            reset_cycles=4, wait_cycles=6, retry_cycles=4,
            mdc_half_cycles=2, instantiate_buffers=False,
        )

        # Independent RTL8211E Clause 22 PHY register model
        page = [0]
        ext_page = [0]
        reg1c = [0x0457]  # arbitrary reserved bits that must be preserved
        transactions = []
        readback_attempts = [0]
        phyid_attempts = [0]

        def tb():
            prev_mdc = 0
            state = "PREAMBLE"
            ones = 0
            bits = 0
            shift_in = 0
            op = 0
            phy = 0
            reg = 0
            resp = 0
            seen_reset_low = False
            ready_cycle = None

            for cycle in range(8000):
                rst_val = yield rst_n
                mdc = yield pads.mdc
                oe = yield pads.mdio_oe
                mo = yield pads.mdio_o
                if rst_val == 0:
                    seen_reset_low = True
                    self.assertEqual(mdc, 0, "MDC toggled while PHY reset asserted")
                    self.assertEqual(oe, 0, "MDIO driven while PHY reset asserted")
                if prev_mdc == 0 and mdc == 1:
                    self.assertEqual(rst_val, 1, "MDC rose before reset release")
                    if state == "PREAMBLE":
                        bit = mo if oe else 1
                        if bit == 1:
                            ones += 1
                        elif oe and ones >= 32 and bit == 0:
                            state = "FRAME"
                            shift_in = 0
                            bits = 1  # first ST bit (0)
                            ones = 0
                        else:
                            ones = 0
                    elif state in ("FRAME", "WRITE_TA"):
                        self.assertEqual(oe, 1, f"MDIO not driven during {state}")
                        bit = mo
                        if state == "FRAME":
                            shift_in = (shift_in << 1) | bit
                            bits += 1
                            if bits == 14:
                                st = (shift_in >> 12) & 3
                                op = (shift_in >> 10) & 3
                                phy = (shift_in >> 5) & 0x1F
                                reg = shift_in & 0x1F
                                self.assertEqual(st, 0b01)
                                self.assertEqual(phy, 1)
                                if op == 0b01:
                                    state = "WRITE_TA"
                                    bits = 0
                                    shift_in = 0
                                elif op == 0b10:
                                    state = "READ_TA"
                                    bits = 0
                                    if page[0] == 0 and reg == 0x02:
                                        phyid_attempts[0] += 1
                                        resp = 0xFFFF if (floating_first_phyid and phyid_attempts[0] == 1) else 0x001C
                                    elif page[0] == 7 and ext_page[0] == 0xA4 and reg == 0x1C:
                                        resp = reg1c[0]
                                        if reject_first_readback and (resp & 0x3800) == 0x3800:
                                            readback_attempts[0] += 1
                                            if readback_attempts[0] == 1:
                                                resp = 0x0457
                                    else:
                                        resp = 0xFFFF
                                else:
                                    self.fail(f"invalid MDIO opcode {op}")
                        elif state == "WRITE_TA":
                            shift_in = (shift_in << 1) | bit
                            bits += 1
                            if bits == 18:
                                ta = (shift_in >> 16) & 3
                                data = shift_in & 0xFFFF
                                self.assertEqual(ta, 0b10)
                                transactions.append(("W", page[0], ext_page[0], reg, data))
                                if reg == 0x1F:
                                    page[0] = data
                                elif reg == 0x1E and page[0] == 7:
                                    ext_page[0] = data
                                elif reg == 0x1C and page[0] == 7 and ext_page[0] == 0xA4:
                                    reg1c[0] = data
                                state = "PREAMBLE"
                                ones = 0
                    elif state == "READ_TA":
                        self.assertEqual(oe, 0, "MDIO driven during read TA")
                        bits += 1
                        if bits == 1:
                            yield pads.mdio_i.eq(0)  # PHY drives 0 on 2nd TA bit
                        elif bits == 2:
                            state = "READ_DATA"
                            bits = 0
                            yield pads.mdio_i.eq((resp >> 15) & 1)
                    elif state == "READ_DATA":
                        self.assertEqual(oe, 0, "MDIO driven during read data")
                        bits += 1
                        if bits < 16:
                            yield pads.mdio_i.eq((resp >> (15 - bits)) & 1)
                        else:
                            transactions.append(("R", page[0], ext_page[0], reg, resp))
                            yield pads.mdio_i.eq(1)
                            state = "PREAMBLE"
                            ones = 0
                prev_mdc = mdc
                if (yield dut.ready):
                    ready_cycle = cycle
                    break
                yield

            self.assertTrue(seen_reset_low)
            self.assertIsNotNone(ready_cycle, "MDIO init never asserted ready")
            self.assertEqual(page[0], 0, "PHY was not restored to page 0")
            self.assertEqual(reg1c[0], 0x3C57, "Reserved bits not preserved or RGMII-ID bits not set")
            expected_retries = int(reject_first_readback) + int(floating_first_phyid)
            self.assertEqual((yield dut.retries), expected_retries)
            return transactions

        run_simulation(dut, tb())
        return transactions

    def test_enables_rgmii_id_and_preserves_reserved_bits(self):
        txns = self._run_sim(reject_first_readback=False)
        self.assertEqual(txns, [
            ("W", 0, 0, 0x1F, 0x0000),
            ("R", 0, 0, 0x02, 0x001C),
            ("W", 0, 0, 0x1F, 0x0007),
            ("W", 7, 0, 0x1E, 0x00A4),
            ("R", 7, 0xA4, 0x1C, 0x0457),
            ("W", 7, 0xA4, 0x1C, 0x3C57),
            ("R", 7, 0xA4, 0x1C, 0x3C57),
            ("W", 7, 0xA4, 0x1F, 0x0000),
            ("R", 0, 0xA4, 0x02, 0x001C),
        ])

    def test_retries_on_bad_readback(self):
        txns = self._run_sim(reject_first_readback=True)
        self.assertEqual(len(txns), 16)
        self.assertEqual(txns[-2:], [("W", 7, 0xA4, 0x1F, 0x0000), ("R", 0, 0xA4, 0x02, 0x001C)])

    def test_retries_on_floating_mdio_phyid(self):
        txns = self._run_sim(floating_first_phyid=True)
        self.assertEqual(txns[1], ("R", 0, 0, 0x02, 0xFFFF))
        self.assertEqual(txns[3], ("R", 0, 0, 0x02, 0x001C))
        self.assertEqual(txns[-2:], [("W", 7, 0xA4, 0x1F, 0x0000), ("R", 0, 0xA4, 0x02, 0x001C)])

    def test_pll_lock_watchdog_pulses_on_link_up_and_replug(self):
        from migen import Signal, run_simulation
        from rgmii import PllLockWatchdog

        enable = Signal()
        locked = Signal()
        dut = PllLockWatchdog(enable, locked, lock_timeout_cycles=6, pulse_cycles=3, sync_locked=False)

        def tb():
            # Held in reset while enable == 0
            for _ in range(4):
                self.assertEqual((yield dut.pll_rst), 1)
                yield
            yield enable.eq(1)
            yield
            # Released into WAIT_LOCK, but locked stays 0 (auto-negotiation pending)
            yield
            self.assertEqual((yield dut.pll_rst), 0)
            for _ in range(10):
                yield
            # Watchdog should have pulsed reset at least once
            self.assertGreaterEqual((yield dut.reset_pulses), 1)
            # Now link comes up at 125 MHz and PLL locks after reset pulse releases
            while (yield dut.pll_rst) == 1:
                yield
            yield locked.eq(1)
            pulses_at_lock = (yield dut.reset_pulses)
            for _ in range(15):
                yield
                self.assertEqual((yield dut.pll_rst), 0)
            self.assertEqual((yield dut.reset_pulses), pulses_at_lock)
            # Simulate cable unplug/replug dropping LOCKED
            yield locked.eq(0)
            for _ in range(12):
                yield
            self.assertGreater((yield dut.reset_pulses), pulses_at_lock)

        run_simulation(dut, tb())


if __name__ == "__main__":
    unittest.main()
