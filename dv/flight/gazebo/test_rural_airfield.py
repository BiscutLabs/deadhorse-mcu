from copy import deepcopy
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from rural_airfield import add_visuals, surface_meshes
from runtime import BUILD, HERE


class RuralAirfieldTest(unittest.TestCase):
    def test_only_field_appearance_changes(self):
        original = ET.parse(HERE/"unalaska.sdf").find("world")
        rural = deepcopy(original)
        add_visuals(rural, "/scene")
        self.assertEqual(rural.findtext("scene/grid"), "false")
        rural.find("scene").remove(rural.find("scene/grid"))
        for world in (original, rural):
            ground = world.find("./model[@name='field']/link")
            for visual in ground.findall("visual"):
                ground.remove(visual)
        self.assertEqual(ET.tostring(rural), ET.tostring(original))

    def test_outer_pastures_cover_conversion_circuit(self):
        BUILD.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            path = Path(tmp)
            surface_meshes(path)
            def footprints(mesh):
                points = [tuple(map(float,line.split()[1:3])) for line in
                          (path/mesh).read_text().splitlines() if line.startswith("v ")]
                for index in range(0,len(points),4):
                    x,y = zip(*points[index:index+4])
                    yield min(x),max(x),min(y),max(y)
            plots = [*footprints("ground.obj"),*footprints("pastures.obj")]
            # One ground surface beneath home, entry, far turn, and every
            # corner of the signed, metre-resolution bench GPS range.
            for x,y in [(0,0),(133,56),(695,210),*((x,y) for x in (-1000,1000) for y in (-1000,1000))]:
                self.assertEqual(sum(w<x<e and s<y<n for w,e,s,n in plots),1,(x,y))
