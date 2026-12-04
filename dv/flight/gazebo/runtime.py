"""Run the pinned Gazebo server, GUI and step client in the same container."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BUILD = ROOT / "build"
IMAGE = json.loads((HERE / "environment.json").read_bytes())["image"]
GZ = "/work/dv/flight/gazebo"


def inside(path):
    return "/work/" + path.resolve().relative_to(ROOT).as_posix()


class Runtime:
    def __init__(self, folder, gui):
        self.folder = folder
        self.output = inside(folder)
        self.name = "deadhorse-gazebo-" + uuid.uuid4().hex[:10]
        self.gui = gui
        self.client = None
        self.client_log = None
        self.child = None

    def execute(self, *args, **kwargs):
        return subprocess.run(["docker", "exec", self.name, "/ros_entrypoint.sh", *args],
                              check=True, **kwargs)

    def start(self, extra_options=()):
        options = ["--mount", f"type=bind,source={ROOT},target=/work", "-w", "/work",
                   "-e", "GZ_PARTITION=" + self.name, "-e", "GZ_IP=127.0.0.1",
                   "-e", "GZ_SIM_SYSTEM_PLUGIN_PATH=" + self.output + "/plugin",
                   "-e", "GZ_SIM_RESOURCE_PATH=" + GZ]
        if self.gui:
            default_socket = "/run/desktop/mnt/host/wslg/.X11-unix" if sys.platform == "win32" else "/tmp/.X11-unix"
            socket = os.environ.get("GAZEBO_X11_SOCKET", default_socket)
            options.extend(["-v", f"{socket}:/tmp/.X11-unix:ro", "-e", "DISPLAY=" + os.environ.get("DISPLAY", ":0"),
                            "-e", "QT_X11_NO_MITSHM=1", "-e", "LIBGL_ALWAYS_SOFTWARE=1"])
            if sys.platform != "win32" and os.environ.get("XAUTHORITY"):
                options.extend(["-v", f"{os.environ['XAUTHORITY']}:/run/xauthority:ro", "-e", "XAUTHORITY=/run/xauthority"])
        subprocess.run(["docker", "run", "-d", "--rm", "--name", self.name, *options, *extra_options,
                        IMAGE, "sleep", "infinity"], check=True, stdout=subprocess.DEVNULL)
        if self.gui:
            self.execute("python3", "-c", "import ctypes; assert ctypes.CDLL('libX11.so.6').XOpenDisplay(None), 'X11 display unavailable'")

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
            cmd += ["--record-path", self.output + "/recording", GZ + "/stallion.sdf"]
        self.serverlog = (self.folder / "server.log").open("wb")
        self.child = subprocess.Popen(["docker", "exec", self.name, "/ros_entrypoint.sh", *server_cpu, *cmd],
                                      stdout=self.serverlog, stderr=subprocess.STDOUT)
        if self.gui:
            gui_config = GZ + "/gui.config"
            if playback:
                # Keep Gazebo's transport-aware scrubber and playback controls.
                gui_config = self.output + "/playback.config"
                self.execute("python3", GZ + "/playback_layout.py", gui_config)
            self.guilog = (self.folder / "gui.log").open("wb")
            self.viewer = subprocess.Popen(["docker", "exec", self.name, "/ros_entrypoint.sh", *gui_cpu, "gz", "sim",
                                            "-g", "--gui-config", gui_config],
                                           stdout=self.guilog, stderr=subprocess.STDOUT)

    def connect(self):
        self.client_log = (self.folder / "client.log").open("wb")
        self.client = subprocess.Popen(["docker", "exec", "-i", self.name, "/ros_entrypoint.sh",
                                        self.output + "/client/world_client"], text=True, bufsize=1,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.client_log)

    def follow(self):
        result = self.execute("gz", "service", "-s", "/gui/follow", "--reqtype", "gz.msgs.StringMsg",
                              "--reptype", "gz.msgs.Boolean", "--timeout", "15000", "--req",
                              'data: "stallion"', text=True, capture_output=True)
        if "true" not in result.stdout:
            raise RuntimeError("Gazebo GUI did not acknowledge the aircraft follow target")
        # Harmonic has separate position and orientation gains. Set both
        # when following a fast-moving model or the camera trails far behind.
        self.execute("gz", "topic", "-t", "/gui/track", "-m", "gz.msgs.CameraTrack", "-p",
                     'track_mode: FOLLOW follow_target {name: "stallion"} '
                     'follow_offset {x: -1.5 y: -1.7 z: 0.70} follow_pgain: 1 track_pgain: 1',
                     stdout=subprocess.DEVNULL)

    def verify_view(self, target):
        for _ in range(8):
            result = self.execute("gz", "topic", "-t", "/gui/camera/pose", "-e", "-n", "1", "--json-output",
                                  text=True, capture_output=True, timeout=8)
            xyz = json.loads(result.stdout)["position"]
            if math.dist(target, [xyz.get(axis, 0) for axis in ("x", "y", "z")]) < 4.5:
                return
        raise RuntimeError("Gazebo follow camera did not reach the aircraft")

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
