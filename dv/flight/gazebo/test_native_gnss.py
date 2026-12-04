import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from check_native_gnss import score
from live_plant import decode, GNSS, PRESSURE, STATE, write_world


class NativeGnssTests(unittest.TestCase):
    def test_negotiated_formats_and_native_source(self):
        def packet(tag):
            return STATE.pack(tag,7,100,200_000_000,1,2,3,0,0,0,0,0,0,0,*([0]*36))
        pressure = PRESSURE.pack(200_000_000,101325.)
        self.assertIsNone(decode(packet(b"SLS1"),7,0)["pressure_pa"])
        self.assertEqual(decode(packet(b"SLS2")+pressure,7,0)["pressure_pa"],101325.)
        self.assertNotIn("gnss_sim_ns",decode(packet(b"SLS2")+pressure,7,0))
        header = packet(b"SLS3")+pressure
        absent = decode(header+GNSS.pack(2**64-1,0,0,0,0,0),7,0)
        self.assertIsNone(absent["gnss_sim_ns"])
        raw = GNSS.pack(100_000_000,1e-5,-2e-5,5,-3,4)
        fix = decode(header+raw,7,0)
        self.assertAlmostEqual(fix["gnss_north_m"],1.105744,places=5)
        self.assertAlmostEqual(fix["gnss_east_m"],-2.226392,places=5)
        self.assertEqual((fix["gnss_east_m_s"],fix["gnss_north_m_s"]),(-3,4))
        with self.assertRaises(ValueError):
            decode(header+GNSS.pack(200_000_001,0,0,0,0,0),7,0)
        with self.assertRaises(ValueError):
            decode(header+raw+b"x",7,0)
        with tempfile.TemporaryDirectory() as path:
            sdf = Path(path)/"live.sdf"
            for navigation in (False,True):
                write_world(sdf,7,navigation)
                tree = ET.parse(sdf)
                self.assertEqual(tree.find('.//sensor[@type="navsat"]') is not None,navigation)
                self.assertEqual(tree.find(".//navigation") is not None,navigation)

    def test_truth_alignment_rejects_swapped_axes_and_late_data(self):
        rows=[]
        for tick in range(501):
            t, fix = tick*.002, tick//50*.1
            rows.append(dict(sim_ns=tick*2_000_000,gnss_sim_ns=tick//50*100_000_000,
                             position=[t*t,-2*t*t,0],linear_velocity=[2*t,-4*t,0],
                             gnss_east_m=fix*fix,gnss_north_m=-2*fix*fix,
                             gnss_east_m_s=2*fix,gnss_north_m_s=-4*fix,
                             gnss_lat_deg=0,gnss_lon_deg=0,gnss_alt_m=0))
        with tempfile.TemporaryDirectory() as path:
            trace = Path(path)/"observations.jsonl"
            def evaluate(observations):
                trace.write_text("".join(json.dumps(r)+"\n" for r in observations))
                return score(trace)
            self.assertEqual(evaluate(rows)["matched"],11)
            with self.assertRaisesRegex(ValueError,"differs from time-matched truth"):
                evaluate([dict(r,gnss_east_m=r["gnss_north_m"]) for r in rows])
            with self.assertRaisesRegex(ValueError,"future GNSS"):
                evaluate([dict(r,gnss_sim_ns=r["gnss_sim_ns"]-160_000_000) for r in rows])


if __name__ == "__main__":
    unittest.main()
