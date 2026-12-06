"""Continuous 500 Hz Gazebo plant. Each instance owns one localhost UDP endpoint."""
import hashlib
import math
from pathlib import Path
import secrets
import shutil
import socket
import struct
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

from runtime import GZ, HERE, Runtime, inside

PORT = 49081
COMMAND = struct.Struct("<4s4Q9H")
STATE = struct.Struct("<4s10Q3I9H27f")
PRESSURE = struct.Struct("<Qd")
GNSS = struct.Struct("<Q5d")
ZERO = (0,) * 9


def write_world(path, token, navigation=False, rural=False, airframe="unalaska", rural_dir=None):
    tree = ET.parse(HERE / "unalaska.sdf")
    world = tree.find("world")
    if rural:
        from rural_airfield import add_visuals
        add_visuals(world, rural_dir or inside(path.parent/"rural"))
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
    if navigation:
        ET.SubElement(plugin, "navigation").text = "true"
    else:
        body = plant.find('./link[@name="body"]')
        body.remove(body.find('./sensor[@type="navsat"]'))
        world.remove(world.find('./plugin[@name="gz::sim::systems::NavSat"]'))
    ET.SubElement(plugin, "live_port").text = str(PORT)
    ET.SubElement(plugin, "session").text = str(token)
    body = plant.find('./link[@name="body"]')
    for name, x, y in (("left", .136, .16), ("right", .136, -.16), ("rear", -.20, 0)):
        for kind in ("collision", "visual"):
            foot = ET.SubElement(body, kind, name="bench_foot_" + name)
            ET.SubElement(foot, "pose").text = f"{x} {y} -0.085 0 0 0"
            ball = ET.SubElement(ET.SubElement(foot, "geometry"), "sphere")
            ET.SubElement(ball, "radius").text = "0.015"
    tree.write(path, encoding="utf-8", xml_declaration=True)


def decode(data, token, arrival):
    (tag, session, seq, sim, deadline, post, sent, received, applied, accepted_at,
     commanded_at, flags, rejected, skipped, *values) = STATE.unpack_from(data)
    sizes = {b"SLS1": STATE.size, b"SLS2": STATE.size+PRESSURE.size,
             b"SLS3": STATE.size+PRESSURE.size+GNSS.size}
    if session != token or len(data) != sizes.get(tag):
        raise ValueError("Unexpected live plant session")
    pressure_ns=pressure_pa=None
    if tag!=b"SLS1":
        stamp,pa=PRESSURE.unpack_from(data,STATE.size)
        if stamp!=2**64-1:
            if stamp>sim or not math.isfinite(pa) or pa<=0:
                raise ValueError("Invalid native pressure timestamp or pressure")
            pressure_ns,pressure_pa=stamp,pa
    navigation = {}
    if tag==b"SLS3":
        fix,lat,lon,alt,ve,vn=GNSS.unpack_from(data,STATE.size+PRESSURE.size)
        if fix==2**64-1:
            fix=lat=lon=alt=ve=vn=east=north=None
        else:
            if (fix>sim or not all(map(math.isfinite,(lat,lon,alt,ve,vn)))
                    or abs(lat)>90 or abs(lon)>180):
                raise ValueError("Invalid native GNSS timestamp or data")
            # WGS84 geodetic to east/north tangent to the SDF datum at latitude=longitude=0.
            phi,lam=math.radians(lat),math.radians(lon)
            e2=6.6943799901413165e-3
            n=6378137.0/math.sqrt(1-e2*math.sin(phi)**2)
            east=(n+alt)*math.cos(phi)*math.sin(lam)
            north=(n*(1-e2)+alt)*math.sin(phi)
        navigation=dict(gnss_sim_ns=fix, gnss_lat_deg=lat, gnss_lon_deg=lon, gnss_alt_m=alt,
                        gnss_east_m=east, gnss_north_m=north, gnss_east_m_s=ve, gnss_north_m_s=vn)
    pwm, v = values[:9], values[9:]
    if (sim != seq * 2_000_000 or not 0 < deadline <= post <= sent or
            flags & ~3 or not all(map(math.isfinite, v))):
        raise ValueError("Invalid timestamp, flags or dynamics in live plant sample")
    w, x, y, z = v[9:13]
    return dict(seq=seq, sim_ns=sim, deadline_ns=deadline, post_ns=post,
                pressure_sim_ns=pressure_ns, pressure_pa=pressure_pa, **navigation,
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
    def __init__(self, folder, gui=True, navigation=False, rural=False, airframe="unalaska"):
        self.folder = Path(folder).resolve()
        self.airframe = airframe
        self.runtime = Runtime(self.folder, gui, rural=rural)
        self.navigation = navigation
        self.token = secrets.randbits(63) + 1
        self.sock = None
        self.first = None
        self.ref = self.last_sent = self.view_seq = self.reset_seq = 0
        self.lock = threading.Lock()

    def start_server(self, publish_port=True):
        self.folder.mkdir(parents=True, exist_ok=True)
        world = self.folder / "live.sdf"
        if world.exists():
            raise FileExistsError(f"Choose a fresh live output directory: {world.parent}")
        rt = self.runtime
        cached_scenery = None
        if rt.rural:
            scenery_key = hashlib.sha256((HERE / "rural_airfield.py").read_bytes()).hexdigest()[:16]
            cached_scenery = self.folder.parent / ".scenery-cache" / scenery_key
        write_world(world, self.token, self.navigation, rural=rt.rural, airframe=self.airframe,
                    rural_dir=inside(cached_scenery) if cached_scenery else None)
        publish=["-p", f"127.0.0.1::{PORT}/udp"] if publish_port else []
        if rt.gui:
            print("  starting Gazebo container...", flush=True)
        rt.start([*publish, "-e", "LP_NUM_THREADS=2"])
        if rt.rural:
            if (cached_scenery / ".ready").is_file():
                if rt.gui:
                    print(f"  using cached rural airfield scenery ({cached_scenery.name})...", flush=True)
            else:
                if rt.gui:
                    print(f"  building rural airfield scenery ({cached_scenery.name}, cached for future runs)...", flush=True)
                cached_scenery.parent.mkdir(parents=True, exist_ok=True)
                tmp_dir = cached_scenery.with_name(f".{cached_scenery.name}.{secrets.token_hex(4)}.tmp")
                try:
                    rt.execute("python3", GZ + "/rural_airfield.py", inside(tmp_dir))
                    (tmp_dir / ".ready").write_text("ok\n")
                    try:
                        tmp_dir.replace(cached_scenery)
                    except OSError:
                        if not (cached_scenery / ".ready").is_file():
                            raise
                        shutil.rmtree(tmp_dir, ignore_errors=True)
                except BaseException:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    raise
        plugin_key = hashlib.sha256(b"".join((HERE / n).read_bytes() for n in (
            "CMakeLists.txt", "stallion_system.cc", "unalaska_forces.hh", "live_link.hh", "environment.json"
        ))).hexdigest()[:16]
        cached_so = self.folder.parent / ".plugin-cache" / plugin_key / "libstallion-plant.so"
        local_plugin = self.folder / "plugin"
        if cached_so.is_file():
            if rt.gui:
                print(f"  using cached physics plugin ({plugin_key})...", flush=True)
            local_plugin.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cached_so, local_plugin / "libstallion-plant.so")
        else:
            if rt.gui:
                print(f"  compiling physics plugin ({plugin_key}, first run takes ~60 s)...", flush=True)
            target = rt.output + "/plugin"
            with (self.folder / "compile.log").open("w") as log:
                rt.execute("cmake", "-S", GZ, "-B", target, "-DCMAKE_BUILD_TYPE=Release",
                           stdout=log, stderr=subprocess.STDOUT)
                rt.execute("cmake", "--build", target, "--target", "stallion-plant", "-j2",
                           stdout=log, stderr=subprocess.STDOUT)
            built_so = local_plugin / "libstallion-plant.so"
            if built_so.is_file():
                cached_so.parent.mkdir(parents=True, exist_ok=True)
                tmp = cached_so.with_name(f".{cached_so.name}.{secrets.token_hex(4)}.tmp")
                try:
                    shutil.copy2(built_so, tmp)
                    tmp.replace(cached_so)
                except BaseException:
                    tmp.unlink(missing_ok=True)
                    raise
        if rt.gui:
            print("  launching Gazebo server and GUI...", flush=True)
        rt.launch(live_world=world, external_clock=publish_port)
        if rt.gui:
            rt.follow()
            rt.verify_view([0,0,.1])
            if rt.rural:
                rt.record_renderer()
            print("  Gazebo GUI ready!", flush=True)

    def connect(self, port):
        self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,1024*1024)
        self.sock.connect(("127.0.0.1",port))
        hello=COMMAND.pack(b"SLH3" if self.navigation else b"SLH2",self.token,0,0,0,*ZERO)
        end=time.perf_counter()+30
        while time.perf_counter()<end:
            if self.runtime.child is not None and self.runtime.child.poll() is not None:
                raise RuntimeError("Gazebo live server exited. See server.log")
            try:
                self.sock.send(hello)
                observed=self.recv(timeout=.15)
                if ((not self.navigation or observed.get("gnss_sim_ns") is not None) and
                    observed["sim_ns"]>=250_000_000 and abs(observed["position"][2]-.1)<.003 and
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

    def camera_offset(self, x, y, z):
        """Update the Gazebo follow-camera offset without disturbing physics or PWM frames."""
        coords = (x, y, z)
        if not all(math.isfinite(c) and -30.0 <= c <= 30.0 for c in coords):
            raise ValueError("Camera offset must be finite and within +/-30 m")
        packed = tuple(32768 + round(c * 1000) for c in coords)
        with self.lock:
            self.view_seq += 1
            at = time.perf_counter_ns()
            self.sock.send(COMMAND.pack(b"SLV1", self.token, self.view_seq, at, self.ref, *packed, *ZERO[3:]))
            return at

    def reset_aircraft(self):
        """Teleport the aircraft back to its initial upright pad pose without resetting sim_ns."""
        with self.lock:
            self.reset_seq += 1
            at = time.perf_counter_ns()
            self.sock.send(COMMAND.pack(b"SLR1", self.token, self.reset_seq, at, self.ref, *ZERO))
            return at

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        self.runtime.close()

    def __exit__(self, *_):
        self.close()


def check_pressure(trace):
    """Score a live transport trace against matched ENU truth and a standard atmosphere."""
    import json
    poses={}
    observed={}
    previous=None
    states=0
    max_age=0
    with trace.open() as rows:
        for row in rows:
            s=json.loads(row)
            now=s["sim_ns"]
            poses[now]=s["position"][2]
            states+=1
            stamp,pa=s["pressure_sim_ns"],s["pressure_pa"]
            if stamp is None and previous is None and pa is None:
                continue
            if stamp is None or not 0<=stamp<=now or not math.isfinite(pa) or pa<=0:
                raise ValueError("Missing or invalid native pressure observation")
            if previous is not None:
                if stamp!=previous and stamp!=previous+20_000_000:
                    raise ValueError("Native pressure sample omitted or timestamp regressed")
                if stamp==previous and pa!=observed[stamp]:
                    raise ValueError("Retained pressure changed without a new source sample")
            previous=stamp
            max_age=max(max_age,now-stamp)
            observed[stamp]=pa
    # The first retained sample can predate the capture. Evaluate at the actual sensor
    # timestamp, rather than the later state that first carried that measurement.
    matched=[(poses[t],pa) for t,pa in observed.items() if t in poses]
    if len(matched)<2 or len(observed)-len(matched)>1:
        raise ValueError("Insufficient timestamp-matched native pressure and altitude")
    low,high=min(matched),max(matched)
    if high[0]-low[0]<.5 or high[1]>=low[1]:
        raise ValueError("Trace must include a rise of at least 0.5 m and decreasing pressure")
    def reference(z):
        return 101325*(1-.0065*z/288.15)**(9.80665/(287.05*.0065))
    error=max(abs(pa-reference(z)) for z,pa in matched)
    if error>=2 or max_age>=40_000_000:
        raise ValueError(f"Pressure error {error} Pa or age {max_age} ns exceeds the check window")
    return dict(states=states,pressure_observations=len(observed),matched=len(matched),
                pressure_period_ms=20,lowest_z_m=low[0],pressure_at_lowest_pa=low[1],
                highest_z_m=high[0],pressure_at_highest_pa=high[1],max_error_pa=error,
                max_retained_age_ms=max_age/1e6)


if __name__=="__main__":
    import argparse
    import json
    parser=argparse.ArgumentParser(description="Score native Gazebo pressure in a live plant transport capture.")
    parser.add_argument("--check-pressure",required=True,type=Path,metavar="OBSERVATIONS_JSONL")
    print(json.dumps(check_pressure(parser.parse_args().check_pressure),indent=2))
