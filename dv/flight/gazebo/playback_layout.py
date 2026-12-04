"""Use the pinned Gazebo scrubber and toolbar with the experiment's camera."""
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

from subprocess import check_output

stock = Path(check_output(["ros2", "pkg", "prefix", "gz_sim_vendor"], text=True).strip())
configs = list(stock.rglob("playback_gui.config"))
if not configs:
    configs = list(Path("/opt/ros/jazzy/opt/gz_sim_vendor/share").rglob("playback_gui.config"))


def elements(path):
    xml = path.read_text().split("?>", 1)[-1]
    return ET.fromstring("<config>" + xml + "</config>")


base = elements(configs[0])
local = elements(Path(__file__).with_name("gui.config"))
scene = "plugin[@filename='MinimalScene']/camera_pose"
base.find(scene).text = local.find(scene).text
if base.find("plugin[@filename='Screenshot']") is None:
    base.append(local.find("plugin[@filename='Screenshot']"))
tracking = "plugin[@filename='CameraTracking']"
existing = base.find(tracking)
if existing is not None:
    base.remove(existing)
base.append(local.find(tracking))
for field in ("width", "height"):
    base.find("window/" + field).text = local.find("window/" + field).text
Path(sys.argv[1]).write_text("\n".join(ET.tostring(child, encoding="unicode") for child in base))
