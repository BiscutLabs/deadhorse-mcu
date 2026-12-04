"""Check the exact routed CDC source identities for warm release."""
import unittest

from run import expected_rows


class WarmReleaseTest(unittest.TestCase):
    reset = "core/soc/resetDomains/"
    endpoint = reset + "released_warmMain_r/first_reg/D"
    sources = (reset + "pin/br/second_reg/C",
               reset + "released_consumerAon_aonConsumerRelease/release_stage_1_reg/C",
               "core/soc/clocks/bootstrap/stable_reg/C", "core/soc/clocks/executor/mainDone_reg/C")

    def matches(self, rows):
        reset_rows = {("por", domain, "CDC-10", "button[0].stable_reg/C",
                       self.reset + f"pin/{branch}/first_reg/CLR")
                      for branch, domain in (("ar", "main8"), ("br", "aon"))}
        return expected_rows(rows | reset_rows)

    def test_exhaustively_audited_aon_launches(self):
        for source in self.sources:
            row = ("aon", "main8", "CDC-10", source, self.endpoint)
            self.assertIn(row, self.matches({row}))

    def test_wrong_clock_class_source_count_or_duplicate(self):
        first, second = self.sources[:2]
        valid = ("aon", "main8", "CDC-10", first, self.endpoint)
        for rows in (set(), {("main8", *valid[1:])}, {("aon", "por", *valid[2:])},
                     {(*valid[:2], "CDC-7", *valid[3:])},
                     {(*valid[:3], "other/C", self.endpoint)},
                     {valid, (*valid[:3], second, self.endpoint)}):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.matches(rows)


if __name__ == "__main__":
    unittest.main()
