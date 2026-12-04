"""Exercise a routed LUT cone whose shared input spans register feedback."""
from graphlib import CycleError
import unittest

from epoch import AON, PORTS, ROOT, derive


class EpochOrderTest(unittest.TestCase):
    first = ROOT + "first_reg/Q"
    owner = ROOT + "second_reg/Q"

    def circuit(self):
        rows = [["CONST", "zero", "GND"], ["CONST", "one", "VCC"]]
        ports = sorted(PORTS)
        merged = ports[0]
        for i, port in enumerate(ports[1:]):
            output = f"or_{i}"
            rows.append(["LUT", output, "LUT2", "4'he", merged, port])
            merged = output
        rows += [["LUT", "shared", "LUT2", "4'h6", self.first, AON],
                 ["LUT", "inverted", "LUT1", "2'h1", "shared"]]
        for reg, data in ((self.owner, "shared"), (self.first, "inverted"), (AON, merged)):
            rows += [["REG", reg, "FDCE", "aon" if reg == AON else "main8", "", "0"],
                     ["INIT", reg, "0"], ["WIRE", reg[:-1] + "D", data],
                     ["WIRE", reg[:-1] + "CE", "one"], ["WIRE", reg[:-1] + "CLR", "zero"]]
        return rows

    def test_current_state_breaks_feedback_and_preserves_shared_lut(self):
        evaluate, _, regs, _, _, inputs = derive(self.circuit())
        first, owner, aon = (1 << regs.index(reg) for reg in (self.first, self.owner, AON))
        for state in range(1 << len(regs)):
            shared = bool(state & first) != bool(state & aon)
            for bits in range(1 << len(inputs)):
                clear, updated, _ = evaluate(state, bits)
                expected = (owner if shared else first) | (aon if bits else 0)
                self.assertEqual((clear, updated), (0, expected))

    def test_purely_combinational_cycle_is_rejected(self):
        rows = self.circuit() + [["LUT", "shared", "LUT3", "8'h96", self.first, AON, "inverted"]]
        with self.assertRaises(CycleError):
            derive(rows)


if __name__ == "__main__":
    unittest.main()
