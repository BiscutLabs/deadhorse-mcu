"""Drive the checked production SoC peer from the same paused Gazebo world."""
import hashlib
import json
from pathlib import PurePosixPath
import subprocess
import uuid

from runtime import BUILD, ROOT


class ControllerProcess:
    """Run a checked Linux peer with newline-delimited sample requests."""
    def __init__(self, args, out, name, proof, *, local=False):
        self.proof = proof
        self.name = "deadhorse-" + name + "-" + uuid.uuid4().hex[:10]
        self.log = (out / (name + ".log")).open("w")
        self.local = local
        command = args
        if not local:
            image = json.loads((BUILD / "env/image.json").read_bytes())["image"]
            command = ["docker", "run", "--rm", "--name", self.name, "--network", "none", "-i",
                       "--mount", f"type=bind,source={ROOT},target=/work,readonly", "-w", "/work",
                       "--entrypoint", args[0], image, *args[1:]]
        self.proc = subprocess.Popen(command,text=True,bufsize=1,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log)

    def start(self):
        if self.proc.stdout.readline().strip() != "READY":
            raise RuntimeError("Controller failed to initialize; see controller log")

    def fields(self, counts):
        self.proc.stdin.write(" ".join(map(str, counts)) + "\n")
        self.proc.stdin.flush()
        fields = self.proc.stdout.readline().split()
        if not fields or fields[0] != "PWM":
            raise RuntimeError("Missing controller PWM reply; see controller log")
        return list(map(int, fields[1:]))

    def close(self):
        try:
            if self.proc.poll() is None:
                try:
                    self.proc.communicate(timeout=10)
                except (BrokenPipeError, subprocess.TimeoutExpired):
                    if self.local:
                        self.proc.kill()
                    else:
                        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)
                    self.proc.wait(timeout=10)
            if self.proc.returncode:
                raise RuntimeError("Controller process exited with code " + str(self.proc.returncode))
        finally:
            self.log.close()


class RtlLink(ControllerProcess):
    def __init__(self, receipt, out):
        receipt = receipt.resolve(strict=True)
        receipt.relative_to(BUILD)
        proof = json.loads(receipt.read_bytes())
        if proof["result"] != "pass":
            raise ValueError("RTL peer requires a passing pin qualification receipt")
        args = proof["peer_args"]
        for path, key in zip(args[:2], ("pin_peer_sha256", "flash_sha256"), strict=True):
            local = (ROOT / PurePosixPath(path).relative_to("/work")).resolve(strict=True)
            local.relative_to(BUILD)
            if hashlib.sha256(local.read_bytes()).hexdigest() != proof[key]:
                raise ValueError("RTL executable or firmware differs from its receipt")
        super().__init__(args, out, "rtl", proof)

    def sample(self, sequence, counts):
        frame, cycles, *widths = self.fields(counts)
        if frame + 1 != sequence or not 0 < cycles < 1200 or len(widths) != 9:
            raise ValueError("RTL sample order or 150 us DMA deadline violated")
        return dict(sequence=sequence, transfer_cycles=cycles, width_us=widths)


class SilLink(ControllerProcess):
    def __init__(self, path, out):
        path = path.resolve(strict=True)
        path.relative_to(BUILD)
        executable = "/work/" + path.relative_to(ROOT).as_posix()
        super().__init__([executable], out, "sil", dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest()))

    def sample(self, sequence, counts):
        frame, *widths = self.fields(counts)
        if frame + 1 != sequence or len(widths) != 9 or any(not 1000 <= w <= 2000 for w in widths):
            raise ValueError("Invalid SIL command order or pulse widths")
        return dict(sequence=sequence, width_us=widths)
