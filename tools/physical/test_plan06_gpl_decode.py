"""Synthetic trace controls for named attribution; no physical tool invocation."""
import unittest

from plan06_gpl_decode import decode


def fixture(first="0.12", last="0.16", boundary=()):
    lines = [f"[INFO GPL-0033] ---- Initialize Nesterov Region: {name}"
             for name in ("Top-level", "test_region")]
    for i in range(53):
        lines.append("[DEBUG GPL-np] NumBackTrak: 1")
        hpwl = 1400 if i == 52 else 1000
        for name in ("", "(test_region)"):
            overflow = "0.6" if not name or i < 51 else first if i == 51 else last
            if i % 10 == 0:
                lines.append(f"{i} | {float(overflow):.4f} | {hpwl:.6e} | +0.00% | 1.00e-08 | {name}")
            for field, value in (("PreviousHPWL", 1000), ("NewHPWL", hpwl), ("PhiCoef", 1),
                                 ("Gradient", 1), ("Phi", 1), ("Overflow", overflow)):
                lines.append(f"[DEBUG GPL-updateNextIter] {field}: {value}")
        lines.append("[DEBUG GPL-np] NewWireLengthCoef: 1")
        if i == 51:
            lines.extend(boundary)
    return lines + ["[WARNING GPL-0323] Divergence detected between consecutive iterations",
                    "Divergence occured in 1 regions.", "[ERROR GPL-0307] RePlAce divergence detected"]


class DecoderTests(unittest.TestCase):
    def test_unique_and_rounding_boundary(self):
        result = decode(fixture())
        self.assertEqual(result["warning"], dict(iteration=52, warning_count=1,
                                               definite=["test_region"], possible=["test_region"]))
        # Native float could be either side of the rounded 0.02 threshold.
        self.assertEqual(decode(fixture(last="0.14"))["status"], "ambiguous")

    def test_reset_and_no_reset(self):
        start = "[INFO GPL-0040] Routability iteration: 1"
        for code in ("0087", "0089"):
            with self.assertRaisesRegex(ValueError, "warning count contradicts"):
                decode(fixture(boundary=[start, f"[INFO GPL-{code}] Reverting"]))
        self.assertEqual(decode(fixture(boundary=[start,"[INFO GPL-0090] Done"]))["status"],
                         "identified")
        with self.assertRaisesRegex(ValueError, "unrecognized routability/reset"):
            decode(fixture(boundary=[start]))

    def test_missing_debug_and_wrong_region(self):
        log = fixture()
        log.remove("[DEBUG GPL-updateNextIter] Gradient: 1")
        with self.assertRaisesRegex(ValueError, "unordered native debug"):
            decode(log)
        log = [s.replace("(test_region)", "(other)") for s in fixture()]
        with self.assertRaisesRegex(ValueError, "periodic roster"):
            decode(log)

    def test_wrong_overflow_hpwl_or_warning_count(self):
        for log, problem in (
            (fixture(last="0.119"), "warning count contradicts"),
            ([s.replace("PreviousHPWL: 1000", "PreviousHPWL: 1110") for s in fixture()],
             "previous HPWL"),
            ([s.replace("in 1 regions", "in 2 regions") for s in fixture()], "warning evidence"),
            (fixture()[:-1], "terminal outcome"),
        ):
            with self.assertRaisesRegex(ValueError, problem):
                decode(log)


if __name__ == "__main__":
    unittest.main()
