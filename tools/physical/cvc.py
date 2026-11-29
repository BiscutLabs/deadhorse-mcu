"""Fetch the hash-locked OSS CVC release or build it in the pinned native environment."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path


LOCK = Path(__file__).with_name("cvc.lock.json")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_hash(path, expected):
    actual = sha(path)
    if actual != expected:
        raise ValueError(f"{path}: expected {expected}, got {actual}")
    return actual


def fetch(lock, archive):
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=archive.parent) as stage:
            downloaded = Path(stage) / "archive"
            with urllib.request.urlopen(lock["archive_url"], timeout=90) as response:
                with downloaded.open("wb") as stream:
                    shutil.copyfileobj(response, stream)
            check_hash(downloaded, lock["archive_sha256"])
            os.replace(downloaded, archive)
    return check_hash(archive, lock["archive_sha256"])


def build(lock, archive, out):
    start = time.monotonic()
    if (platform.machine(), platform.system()) != ("x86_64", "Linux"):
        raise ValueError("Build in the project's pinned x86_64-linux native physical environment")
    tc = {name: Path(root) for name, root in lock["toolchain"].items()}
    for root in tc.values():
        if not root.is_dir():
            raise FileNotFoundError(root)
    out.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as bundle:
        bundle.extractall(out, filter="data")
    source = out / ("open-src-cvc-" + lock["mirror_commit"])
    license_file = source / lock["license_file"]
    check_hash(license_file, lock["license_sha256"])
    source_dir = source / "src"
    # The upstream makefile runs its freshly compiled hexasm by basename.
    paths = [tc[k] / "bin" for k in ("gcc", "binutils", "make", "bash", "coreutils")]
    env = {"PATH": os.pathsep.join(map(str, [*paths, source_dir])), "LC_ALL": "C",
           "TZ": "UTC", "SOURCE_DATE_EPOCH": str(lock["source_date_epoch"])}
    cflags = ("-std=gnu89 -fcommon -fno-pie -no-pie -pipe -O1 -D__RHEL6X__ "
              f"-I../pli_incs -I{tc['zlib_dev']}/include")
    lib = tc["zlib"] / "lib"
    make = [str(tc["make"] / "bin/make"), "-f", "makefile.cvc64",
            f"SHELL={tc['bash']}/bin/bash", f"CFLAGS={cflags}",
            f"LIBS=-L{lib} -Wl,-rpath,{lib} -lm -ldl -lpthread -lz"]
    # Upstream emits the runtime objects as side effects. Finish their producers
    # before the serial hexasm/link step, even on machines with many build cores.
    commands = [[*make, "-j8", "--eval=objects: $(MAINOBJ) $(OBJS) exe_main.o hexasm.o", "objects"],
                [*make, "-j1", "cvc64"]]
    with (out / "build.log").open("w") as log:
        for cmd in commands:
            subprocess.run(cmd, cwd=source_dir, env=env, stdout=log,
                           stderr=subprocess.STDOUT, check=True)
    (out / "bin").mkdir()
    exe = out / "bin/cvc64"
    shutil.copy2(source_dir / "cvc64", exe)
    shutil.copyfile(license_file, out / license_file.name)
    digest = check_hash(exe, lock["executable_sha256"])
    receipt = {"status": "pass", "executable": "bin/cvc64", "executable_sha256": digest,
               "archive_sha256": lock["archive_sha256"], "lock_sha256": sha(LOCK),
               "builder_sha256": sha(Path(__file__)), "license_sha256": sha(license_file),
               "toolchain": lock["toolchain"], "commands": commands,
               "elapsed_seconds": round(time.monotonic() - start, 3)}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(f"{exe} {digest}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path, help="verified archive cache")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--fetch-only", action="store_true")
    action.add_argument("--output", type=Path, help="fresh native build directory")
    args = parser.parse_args()
    lock = json.loads(LOCK.read_text())
    print(f"archive {fetch(lock, args.archive)}", flush=True)
    if args.output:
        build(lock, args.archive.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
