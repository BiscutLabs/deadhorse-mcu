import tempfile
import unittest
from pathlib import Path

from boundary import chip_evidence


class ChipBoundaryTest(unittest.TestCase):
    def test_only_standalone_hold_routing_annotation_is_ignored(self):
        header = b"// Design : chip_core\n`timescale 1ps/1ps\n"
        annotation = rb'  (* \PinAttr:I2:HOLD_DETOUR  = "190" *) '
        cell = b"LUT2 #(.INIT(4'h6)) u (.I0(a), .I1(b), .O(c));\n"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "core.v"

            def evidence(body):
                path.write_bytes(header + body)
                return chip_evidence(path)

            raw, logic, count = evidence(cell)
            self.assertEqual(count, 0)
            annotated, checked, count = evidence(annotation + b"\n" + cell)
            self.assertNotEqual(annotated, raw)
            self.assertEqual((checked, count), (logic, 1))
            for altered in (cell.replace(b"4'h6", b"4'h8"), cell.replace(b".I0(a)", b".I0(b)"),
                            annotation + cell, annotation.replace(b"I2:", b"O:") + b"\n" + cell):
                with self.subTest(altered=altered):
                    self.assertNotEqual(evidence(altered)[1], logic)
