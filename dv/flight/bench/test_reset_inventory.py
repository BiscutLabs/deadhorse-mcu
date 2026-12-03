"""Exercise the exact reset-launch matcher using small named physical inventories."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"fpga/nexys-video/qualification"))
from check import reset_rows


class ResetInventoryTest(unittest.TestCase):
    targets={("main8","CDC-10","ar/first_reg/CLR"),("aon","CDC-10","br/first_reg/CLR")}
    cpu="button[0].stable_reg/C"
    por="core/soc/por/released_reg/C"

    def rows(self,cause):
        return {("por",dest,rule,cause,end) for dest,rule,end in self.targets}

    def test_each_valid_source_is_retained(self):
        for source in (self.cpu,self.por):
            data=self.rows(source)
            self.assertEqual(reset_rows(data,self.targets),data)

    def test_unverified_duplicate_missing_or_wrong_kind_fails(self):
        correct=self.rows(self.cpu)
        for bad in (self.rows("other/C"),correct|self.rows(self.por),set(),
                    {(s,d,"CDC-7",a,e) for s,d,_,a,e in correct},
                    {(s,"tck",r,a,e) for s,_,r,a,e in correct}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                reset_rows(bad,self.targets)


if __name__=="__main__":
    unittest.main()
