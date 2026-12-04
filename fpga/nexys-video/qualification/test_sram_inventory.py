"""Exercise the two allowed SRAM geometries independently of Vivado."""
import unittest

from check import sram_rows


class SramInventoryTest(unittest.TestCase):
    def inventory(self, banks):
        pins = []
        for number in range(banks):
            suffix = f"_{number}" if number else ""
            prefix = "core/soc/digital/memory/outputs_memory" + suffix
            pins.extend(f"{prefix}/memory_ext/row_{row}/DP.HIGH/WE" for row in range(1024))
        retained = "core/soc/digital/subsystem/retained/memory"
        pins.extend(f"{retained}/memory_ext/row_{row}/SP.LOW/WE" for row in range(512))
        return pins

    def resets(self, pins):
        return {("por", "aon" if "/retained/" in pin else "main8", "CDC-13",
                 "core/soc/por/released_reg/C", pin) for pin in pins}

    def test_default_and_expanded_geometry_are_distinct(self):
        small, large = self.inventory(4), self.inventory(8)
        self.assertEqual(len(sram_rows(small, self.resets(small))), 9216)
        self.assertEqual(len(sram_rows(large, self.resets(large), 32)), 17408)
        for pins, size in ((small, 32), (large, 16)):
            with self.subTest(size=size), self.assertRaises(ValueError):
                sram_rows(pins, self.resets(pins), size)

    def test_equal_total_does_not_cover_another_bank_or_duplicate(self):
        pins = self.inventory(8)
        wrong_bank = pins[0].replace("outputs_memory/", "outputs_memory_7/").replace("row_0/", "row_1024/")
        for replacement in (pins[1], wrong_bank,
                            pins[0].replace("outputs_memory/", "outputs_memory_8/")):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                changed = [replacement, *pins[1:]]
                sram_rows(changed, self.resets(changed), 32)


if __name__ == "__main__":
    unittest.main()
