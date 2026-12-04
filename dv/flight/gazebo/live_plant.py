"""Continuous 500 Hz Gazebo plant. Each instance owns one localhost UDP endpoint."""
import math
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

from runtime import GZ, HERE, Runtime

PORT = 49081
COMMAND = struct.Struct("<4s4Q9H")
STATE = struct.Struct("<4s10Q3I9H27f")
ZERO = (0,) * 9


def write_world(path, token):
    tree = ET.parse(HERE / "stallion.sdf")
    world = tree.find("world")
    world.find("physics/max_step_size").text = "0.002"
    world.find("physics/real_time_factor").text = "0"
    scene = world.find('./plugin[@name="gz::sim::systems::SceneBroadcaster"]')
    for name in ("dynamic_pose_hertz", "state_hertz"):
        ET.SubElement(scene, name).text = "30"
    plant = world.find('./model[@name="stallion"]')
    plant.find("pose").text = "0 0 0.100 0 0 0"
    plant.find('.//sensor[@type="imu"]/update_rate').text = "500"
    plant.find(".//odom_publish_frequency").text = "500"
    for uri in plant.findall(".//mesh/uri"):
        uri.text = GZ + "/" + uri.text
    plugin = plant.find('./plugin[@name="stallion::Plant"]')
    ET.SubElement(plugin, "live_port").text = str(PORT)
    ET.SubElement(plugin, "session").text = str(token)
    body = plant.find('./link[@name="body"]')
    for name, x, y in (("left", .16, .19), ("right", .16, -.19), ("rear", -.29, 0)):
        for kind in ("collision", "visual"):
            foot = ET.SubElement(body, kind, name="bench_foot_" + name)
            ET.SubElement(foot, "pose").text = f"{x} {y} -0.085 0 0 0"
            ball = ET.SubElement(ET.SubElement(foot, "geometry"), "sphere")
            ET.SubElement(ball, "radius").text = "0.015"
    tree.write(path, encoding="utf-8", xml_declaration=True)


def decode(data, token, arrival):
    (tag, session, seq, sim, deadline, post, sent, received, applied, accepted_at,
     commanded_at, flags, rejected, skipped, *values) = STATE.unpack(data)
    if tag != b"SLS1" or session != token:
        raise ValueError("Unexpected live plant session")
    pwm, v = values[:9], values[9:]
    if (sim != seq * 2_000_000 or not 0 < deadline <= post <= sent or
            flags & ~3 or not all(map(math.isfinite, v))):
        raise ValueError("Invalid timestamp, flags or dynamics in live plant sample")
    w, x, y, z = v[9:13]
    return dict(seq=seq, sim_ns=sim, deadline_ns=deadline, post_ns=post,
                source_wall_ns=sent, arrival_ns=arrival, received_pwm_seq=received,
                applied_pwm_seq=applied, pwm_receive_ns=accepted_at, pwm_host_ns=commanded_at,
                rejected=rejected, superseded=skipped, output_enabled=bool(flags & 1),
                link_stale=bool(flags & 2), pwm_us=pwm, accel=v[:3], gyro=v[3:6],
                position=v[6:9], quaternion_wxyz=v[9:13], linear_velocity=v[13:16],
                angular_velocity=v[16:19], joint_rad=v[19:25], tilt_rad=v[19:21],
                wing_vertical_force_N=v[25], airspeed_m_s=v[26],
                roll_deg=math.degrees(math.atan2(2*(w*x+y*z), 1-2*(x*x+y*y))))


class LivePlant:
    """One receiver thread and one PWM producer may use this context concurrently."""
    def __init__(self, folder, gui=True):
        self.folder = Path(folder).resolve()
        self.runtime = Runtime(self.folder, gui)
        self.token = secrets.randbits(63) + 1
        self.sock = None
        self.first = None
        self.ref = self.last_sent = 0
        self.lock = threading.Lock()

    def start_server(self, publish_port=True):
        self.folder.mkdir(parents=True, exist_ok=True)
        world = self.folder / "live.sdf"
        if world.exists():
            raise FileExistsError(f"Choose a fresh live output directory: {world.parent}")
        write_world(world, self.token)
        rt = self.runtime
        publish=["-p", f"127.0.0.1::{PORT}/udp"] if publish_port else []
        rt.start([*publish, "-e", "LP_NUM_THREADS=2"])
        target=rt.output+"/plugin"
        with (self.folder / "compile.log").open("w") as log:
            rt.execute("cmake","-S",GZ,"-B",target,"-DCMAKE_BUILD_TYPE=Release",
                       stdout=log,stderr=subprocess.STDOUT)
            rt.execute("cmake","--build",target,"--target","stallion-plant","-j2",
                       stdout=log,stderr=subprocess.STDOUT)
        rt.launch(live_world=world)
        if rt.gui:
            rt.follow()
            rt.verify_view([0,0,.1])

    def connect(self, port):
        self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,1024*1024)
        self.sock.connect(("127.0.0.1",port))
        hello=COMMAND.pack(b"SLH1",self.token,0,0,0,*ZERO)
        end=time.perf_counter()+30
        while time.perf_counter()<end:
            if self.runtime.child is not None and self.runtime.child.poll() is not None:
                raise RuntimeError("Gazebo live server exited. See server.log")
            try:
                self.sock.send(hello)
                observed=self.recv(timeout=.15)
                if (observed["sim_ns"]>=250_000_000 and abs(observed["position"][2]-.1)<.003 and
                    abs(observed["accel"][2]-9.80665)<.05 and max(map(abs,observed["gyro"]))<.005):
                    self.first=observed
                    return
            except (TimeoutError,ConnectionResetError,ConnectionRefusedError):
                continue
        raise TimeoutError("No timestamp-matched Gazebo plant and IMU sample after 30 s")

    def __enter__(self):
        try:
            self.start_server()
            mapping=subprocess.check_output(["docker","port",self.runtime.name,f"{PORT}/udp"],text=True)
            self.connect(int(mapping.strip().split(":")[-1]))
            return self
        except BaseException:
            self.close()
            raise

    def recv(self, timeout=1.0):
        if self.first is not None:
            state, self.first = self.first, None
            return state
        self.sock.settimeout(timeout)
        data = self.sock.recv(2048)
        state = decode(data, self.token, time.perf_counter_ns())
        with self.lock:
            self.ref = max(self.ref, state["source_wall_ns"])
        return state

    def pwm(self, seq, widths):
        """Publish one new frame. All nine disabled outputs are represented by zero."""
        widths = tuple(widths)
        if (len(widths) != 9 or not all(type(w) is int for w in widths) or
                (widths != ZERO and not all(900 <= w <= 2100 for w in widths))):
            raise ValueError("Expected nine measured pulse widths or all zero")
        with self.lock:
            if type(seq) is not int or not self.last_sent < seq < 2**64:
                raise ValueError("Physical PWM frame ID must increase")
            at = time.perf_counter_ns()
            self.sock.send(COMMAND.pack(b"SLP1", self.token, seq, at, self.ref, *widths))
            self.last_sent = seq
            return at

    def pace(self, status_seq, faster_ppm):
        """Renew a simulator wall-period correction using a physical STATUS sequence."""
        if type(faster_ppm) is not int or abs(faster_ppm)>2000 or not 0<status_seq<2**64:
            raise ValueError("Wall clock trim requires a status sequence and a correction within 2000 ppm")
        with self.lock:
            at=time.perf_counter_ns()
            self.sock.send(COMMAND.pack(b"SLC1",self.token,status_seq,at,self.ref,2000+faster_ppm,*ZERO[1:]))
            return at,self.ref

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        self.runtime.close()

    def __exit__(self, *_):
        self.close()
