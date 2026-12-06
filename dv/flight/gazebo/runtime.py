"""Run the pinned Gazebo server, GUI and step client in the same container."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BUILD = ROOT / "build"
IMAGE = json.loads((HERE / "environment.json").read_bytes())["image"]
GZ = "/work/dv/flight/gazebo"


def inside(path):
    return "/work/" + path.resolve().relative_to(ROOT).as_posix()


class Runtime:
    def __init__(self, folder, gui, rural=False):
        self.folder = folder
        self.output = inside(folder)
        self.name = "deadhorse-gazebo-" + uuid.uuid4().hex[:10]
        self.gui = gui
        self.rural = rural
        self.follow_offset = (-1.95,-0.92,.36) if rural else (-1.2,-1.3,.55)
        self.rural_gui_config = None
        self.client = None
        self.client_log = None
        self.child = None
        self.viewer = None
        self.gui_cmd = None

    def execute(self, *args, **kwargs):
        return subprocess.run(["docker", "exec", self.name, "/ros_entrypoint.sh", *args],
                              check=True, **kwargs)

    def start(self, extra_options=()):
        options = ["--mount", f"type=bind,source={ROOT},target=/work", "-w", "/work",
                   "-e", "GZ_PARTITION=" + self.name, "-e", "GZ_IP=127.0.0.1",
                   "-e", "GZ_SIM_SYSTEM_PLUGIN_PATH=" + self.output + "/plugin",
                   "-e", "GZ_SIM_RESOURCE_PATH=" + GZ]
        local_cpuset = BUILD/"flight/F07/gazebo-cpuset.txt"
        cpuset = os.environ.get("GAZEBO_HIL_CPUSET")
        if cpuset is None and local_cpuset.is_file():
            cpuset = local_cpuset.read_text().strip()
        if cpuset:
            options.extend(["--cpuset-cpus", cpuset])
        if self.gui:
            default_socket = "/run/desktop/mnt/host/wslg/.X11-unix" if sys.platform == "win32" else "/tmp/.X11-unix"
            socket = os.environ.get("GAZEBO_X11_SOCKET", default_socket)
            options.extend(["-v", f"{socket}:/tmp/.X11-unix:ro", "-e", "DISPLAY=" + os.environ.get("DISPLAY", ":0"),
                            "-e", "QT_X11_NO_MITSHM=1"])
            if sys.platform != "win32" and os.environ.get("XAUTHORITY"):
                options.extend(["-v", f"{os.environ['XAUTHORITY']}:/run/xauthority:ro", "-e", "XAUTHORITY=/run/xauthority"])
        def launch(graphics):
            subprocess.run(["docker", "run", "-d", "--rm", "--name", self.name, *options,
                            *graphics, *extra_options, IMAGE, "sleep", "infinity"], check=True,
                           stdout=subprocess.DEVNULL)

        software = ["-e", "LIBGL_ALWAYS_SOFTWARE=1"]
        hardware = []
        if self.rural and self.gui:
            if sys.platform == "win32":
                hardware = ["--device=/dev/dxg", "-v", "/usr/lib/wsl:/usr/lib/wsl:ro",
                            "-e", "LD_LIBRARY_PATH=/usr/lib/wsl/lib", "-e", "GALLIUM_DRIVER=d3d12",
                            "-e", "QT_XCB_GL_INTEGRATION=xcb_glx", "-e", "__EGL_VENDOR_LIBRARY_FILENAMES=/dev/null"]
            elif Path("/dev/dri").exists():
                hardware = ["--device=/dev/dri"]
        if hardware:
            try:
                launch(hardware)
                self.configure_display()
                return
            except subprocess.CalledProcessError as exc:
                (self.folder/"gpu-fallback.log").write_text(str(exc)+"\n"+str(exc.stderr or ""))
                subprocess.run(["docker","rm","-f",self.name],capture_output=True)
                launch(software)
        else:
            launch(software if self.gui else [])
        if self.gui:
            self.execute("python3", "-c", "import ctypes; assert ctypes.CDLL('libX11.so.6').XOpenDisplay(None), 'X11 display unavailable'")
            if self.rural:
                self.configure_display()

    def configure_display(self):
        self.execute("g++", GZ + "/display_probe.cc", "-lX11", "-lGL", "-o", "/tmp/display-probe")
        result = self.execute("/tmp/display-probe", text=True, capture_output=True)
        renderer, version, dimensions = result.stdout.strip().splitlines()
        width, height = map(int, dimensions.split())
        # Leave room for the title bar and Windows taskbar on an ultrawide display.
        width, height = min(2560, max(640, width-64)), min(1440, max(480, height-112))
        config = (HERE/"gui.config").read_text()
        root = ET.fromstring("<config>"+config.split("?>",1)[-1]+"</config>")
        root.find("window/width").text = str(width)
        root.find("window/height").text = str(height)
        clip = ET.SubElement(root.find("plugin[@filename='MinimalScene']"),"camera_clip")
        ET.SubElement(clip,"near").text = "0.05"
        ET.SubElement(clip,"far").text = "10000"
        root.find("plugin[@filename='CameraTracking']/follow_offset").text = " ".join(map(str,self.follow_offset))
        (self.folder/"pilot-gui.config").write_text("\n".join(ET.tostring(el,encoding="unicode") for el in root))
        self.rural_gui_config = self.output+"/pilot-gui.config"
        (self.folder/"display.json").write_text(json.dumps(dict(renderer=renderer,version=version,
            display=dimensions, requested_window=[width,height]),indent=2))

    def build(self):
        with (self.folder / "compile.log").open("w") as log:
            for source, target in [(GZ, "plugin"), (GZ + "/host", "client")]:
                dest = f"{self.output}/{target}"
                self.execute("cmake", "-S", source, "-B", dest, "-DCMAKE_BUILD_TYPE=Release",
                             stdout=log, stderr=subprocess.STDOUT)
                self.execute("cmake", "--build", dest, "-j4", stdout=log, stderr=subprocess.STDOUT)

    def launch(self, playback=None, live_world=None, external_clock=False):
        # Server and GUI have independent lifetimes; the HIL driver owns stepping.
        cmd = ["gz", "sim", "-v", "3", "-s"]
        server_cpu, gui_cpu = [], []
        if live_world and (self.gui or external_clock):
            # Keep wall-clock HIL physics on dedicated cores, including headless
            # board regressions. A software renderer uses a separate pair.
            topology = self.execute("python3", "-c",
                "import os,json,pathlib; cpus=sorted(os.sched_getaffinity(0)); "
                "print(json.dumps([[c,pathlib.Path(f'/sys/devices/system/cpu/cpu{c}/topology/"
                "thread_siblings_list').read_text().strip()] for c in cpus]))",
                capture_output=True, text=True)
            cores = {}
            for cpu, siblings in json.loads(topology.stdout):
                cores.setdefault(siblings, []).append(cpu)
            groups = list(cores.values())
            if len(groups) >= 4:
                def cpu_list(selected):
                    return ",".join(str(cpu) for group in selected for cpu in group)
                server_cpu = ["taskset", "-c", cpu_list(groups[-2:])]
                if self.gui:
                    gui_cpu = ["taskset", "-c", cpu_list(groups[-4:-2])]
            (self.folder / "cpu-affinity.json").write_text(json.dumps(
                {"server": server_cpu, "gui": gui_cpu, "allowed_cores": groups}, indent=2))
        if playback:
            cmd += ["--playback", inside(playback)]
        elif live_world:
            cmd += ["-r", inside(live_world)]
        else:
            cmd += ["--record-path", self.output + "/recording", GZ + "/unalaska.sdf"]
        self.serverlog = (self.folder / "server.log").open("wb")
        self.child = subprocess.Popen(["docker", "exec", self.name, "/ros_entrypoint.sh", *server_cpu, *cmd],
                                      stdout=self.serverlog, stderr=subprocess.STDOUT)
        if self.gui:
            gui_config = self.rural_gui_config or GZ + "/gui.config"
            if playback:
                # Keep Gazebo's transport-aware scrubber and playback controls.
                gui_config = self.output + "/playback.config"
                self.execute("python3", GZ + "/playback_layout.py", gui_config)
            self.gui_cmd = ["docker", "exec", self.name, "/ros_entrypoint.sh", *gui_cpu, "gz", "sim",
                            "-g", "--gui-config", gui_config]
            self.guilog = (self.folder / "gui.log").open("wb")
            self.viewer = subprocess.Popen(self.gui_cmd, stdout=self.guilog, stderr=subprocess.STDOUT)

    def connect(self):
        self.client_log = (self.folder / "client.log").open("wb")
        self.client = subprocess.Popen(["docker", "exec", "-i", self.name, "/ros_entrypoint.sh",
                                        self.output + "/client/world_client"], text=True, bufsize=1,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.client_log)

    def follow(self):
        for attempt in range(3):
            result = self.execute("gz", "service", "-s", "/gui/follow", "--reqtype", "gz.msgs.StringMsg",
                                  "--reptype", "gz.msgs.Boolean", "--timeout", "15000", "--req",
                                  'data: "stallion"', text=True, capture_output=True)
            if "true" in result.stdout:
                break
            if self.viewer and self.viewer.poll() is not None and attempt < 2:
                # Transient WSL2 NVIDIA D3D12 GLX segfault on Qt init: retry once, then fall back to software GL.
                extra = ["-e", "LIBGL_ALWAYS_SOFTWARE=1", "-e", "GALLIUM_DRIVER=llvmpipe"] if attempt == 1 else []
                retry_cmd = ["docker", "exec", *extra, *self.gui_cmd[2:]]
                self.guilog.write(f"\n--- GUI exited ({self.viewer.returncode}), retrying (attempt {attempt + 2}) ---\n".encode())
                self.guilog.flush()
                self.viewer = subprocess.Popen(retry_cmd, stdout=self.guilog, stderr=subprocess.STDOUT)
                continue
            raise RuntimeError("Gazebo GUI did not acknowledge the aircraft follow target")
        # Harmonic has separate position and orientation gains. Set both
        # when following a fast-moving model or the camera trails far behind.
        x,y,z = self.follow_offset
        self.execute("gz", "topic", "-t", "/gui/track", "-m", "gz.msgs.CameraTrack", "-p",
                     'track_mode: FOLLOW follow_target {name: "stallion"} '
                     f'follow_offset {{x: {x} y: {y} z: {z}}} follow_pgain: 1 track_pgain: 1',
                     stdout=subprocess.DEVNULL)

    def verify_view(self, target):
        for _ in range(8):
            result = self.execute("gz", "topic", "-t", "/gui/camera/pose", "-e", "-n", "1", "--json-output",
                                  text=True, capture_output=True, timeout=8)
            xyz = json.loads(result.stdout)["position"]
            if math.dist(target, [xyz.get(axis, 0) for axis in ("x", "y", "z")]) < 4.5:
                return
        raise RuntimeError("Gazebo follow camera did not reach the aircraft")

    def record_renderer(self):
        # Ogre may choose a different context from the GLX availability probe.
        log = self.folder/"ogre2.log"
        subprocess.run(["docker","cp",self.name+":/root/.gz/rendering/ogre2.log",str(log)],check=True)
        renderer = next(line.split("GL_RENDERER = ",1)[1] for line in log.read_text(
            errors="replace").splitlines() if "GL_RENDERER = " in line)
        path = self.folder/"display.json"
        display = json.loads(path.read_bytes())
        display["gazebo_renderer"] = renderer
        path.write_text(json.dumps(display,indent=2))

    def snapshot(self, name="view"):
        folder = self.folder / name
        folder.mkdir()
        self.execute("gz", "service", "-s", "/gui/screenshot", "--reqtype", "gz.msgs.StringMsg",
                     "--reptype", "gz.msgs.Boolean", "--timeout", "8000",
                     "--req", 'data: "' + inside(folder) + '"', stdout=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            for file in folder.glob("*.png"):
                if file.stat().st_size:
                    image = folder / "stallion.png"
                    file.rename(image)
                    return image.name
            time.sleep(.1)
        raise RuntimeError("Gazebo GUI did not save the 3D view")

    def step(self, op, pwm, impulse):
        self.client.stdin.write(" ".join(map(str, [op, *pwm, impulse])) + "\n")
        self.client.stdin.flush()
        line = self.client.stdout.readline()
        if not line:
            raise RuntimeError("Gazebo step client exited; see client.log and server.log")
        values = line.split()
        if len(values) != 21:
            raise ValueError("Malformed Gazebo observation: " + line)
        stamp = int(values[0])
        v = [float(s) for s in values[1:]]
        if not all(map(math.isfinite, v)):
            raise ValueError("Non-finite Gazebo truth or IMU")
        w, x, y, z = v[9:13]
        return dict(sim_ns=stamp, accel=v[0:3], gyro=v[3:6], position=v[6:9],
                    quaternion_wxyz=v[9:13], angular_velocity=v[13:16], tilt_rad=v[16:18],
                    wing_vertical_force_N=v[18], airspeed_m_s=v[19],
                    roll_deg=math.degrees(math.atan2(2*(w*x+y*z), 1-2*(x*x+y*y))))

    def close(self):
        if self.client:
            if self.client.poll() is None:
                self.client.stdin.close()
                try:
                    self.client.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    self.client.kill()
                    self.client.wait()
            self.client_log.close()
        if self.child and self.child.poll() is None:
            # Let the log recorder flush its SQLite database before removing the container.
            subprocess.run(["docker", "exec", self.name, "pkill", "-INT", "-f", "^gz sim"], capture_output=True)
            try:
                self.child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                pass
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)
        for item in ("serverlog", "guilog"):
            if hasattr(self, item):
                getattr(self, item).close()
