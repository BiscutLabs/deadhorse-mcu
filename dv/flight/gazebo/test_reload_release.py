"""Exercise the normal programming gate without opening a board or running Vivado."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"fpga/nexys-video/bringup"))
import bitfile


class ReloadReleaseTest(unittest.TestCase):
    def setUp(self):
        bitfile.PRODUCTS.mkdir(exist_ok=True)
        self.temp=tempfile.TemporaryDirectory(dir=bitfile.PRODUCTS)
        self.addCleanup(self.temp.cleanup)
        self.out=Path(self.temp.name)
        self.bit=self.out/"test.bit"
        self.bit.write_bytes(b"test bit")
        self.dcp=self.out/"routed.dcp"
        self.dcp.write_bytes(b"test route")
        self.q=self.out/"qualification"
        self.q.mkdir()
        self.result={"errors":{},"unwaived":[],"counts":dict.fromkeys(("sram","por","interfaces","control","roots"),1),
                     "checkpoint_sha256":bitfile.digest(self.dcp)}

    def cmd(self,*args):
        return subprocess.run([sys.executable,"-B",str(Path(bitfile.__file__)),*args],capture_output=True)

    def publish_route(self):
        (self.q/"result.json").write_text(json.dumps(self.result))
        self.assertEqual(self.cmd("publish",self.bit,self.dcp).returncode,0)

    def test_legacy_route_still_programmable(self):
        self.publish_route()
        self.assertEqual(self.cmd("verify",self.bit).returncode,0)

    def test_no_program_without_complete_and_intact_fixture_release(self):
        self.result["required_fixture_release"]=bitfile.RELOADABLE
        self.publish_route()
        self.assertFalse(self.bit.with_suffix(".bit.json").exists())
        self.assertEqual(self.cmd("verify-route",self.bit).returncode,0)
        self.assertNotEqual(self.cmd("verify",self.bit).returncode,0)
        route=json.loads(self.bit.with_suffix(".bit.route.json").read_text())
        (self.q/"reload-reset").mkdir()
        timing=self.q/"reload-reset/reset-timing.tsv"
        timing.write_bytes(b"test timing table")
        pin=self.out/"qualified-pin-map.tsv"
        pin.write_bytes(b"test pin map")
        proof=self.out/"fixture-proof.json"
        identity="12"*16
        emission={"test.sv":"ab"*32}
        proof.write_text(json.dumps({"status":"passed","fixture_id":identity,"fixture_emission_sha256":emission}))
        side={"profile":bitfile.RELOADABLE,"main_sram_bytes":32768,"flash_bytes":65536,"fixture_id":identity,
              "fixture_emission_sha256":emission,"fixture_proof_sha256":bitfile.digest(proof),"pin_map_sha256":bitfile.digest(pin),
              "cold_reset_timing_sha256":bitfile.digest(timing),**route}
        side_path=self.out/"gazebo-hil.json"
        side_path.write_text(json.dumps(side))
        self.assertNotEqual(self.cmd("verify",self.bit).returncode,0)
        bitfile.publish_verified_fixture(self.bit,route)
        self.assertEqual(self.cmd("verify",self.bit).returncode,0)
        for path in (side_path,pin,proof,timing):
            old=path.read_bytes()
            path.write_bytes(old+b" ")
            self.assertNotEqual(self.cmd("verify",self.bit).returncode,0)
            path.write_bytes(old)
        side_path.unlink()
        self.assertNotEqual(self.cmd("verify",self.bit).returncode,0)


if __name__=="__main__":
    unittest.main()
