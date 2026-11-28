"""Revalidate reset diagnostic source joins in the original RTL environment.

The native physical screen seals its own tool/ODB/Liberty inputs. This step
checks the complete production evidence closure that belongs to the separate
RTL tool environment. Neither step grants timing or full reset-class acceptance.
"""
import argparse
import hashlib
import json
from pathlib import Path
import time

ROOT = Path(__file__).resolve().parents[2]


def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manifest', required=True, type=Path)
    p.add_argument('--screen', required=True, type=Path, action='append')
    p.add_argument('--output', required=True, type=Path)
    a = p.parse_args(); started = time.monotonic()
    manifest = (ROOT / a.manifest).resolve(); out = (ROOT / a.output).resolve()
    out.relative_to(ROOT / 'build'); out.mkdir(parents=True, exist_ok=False)
    manifest_hash = sha(manifest); source = json.loads(manifest.read_text())
    assert source['status'] == 'diagnostic_partial_classification'
    inputs = {str(Path(__file__).resolve()): sha(__file__), str(manifest): manifest_hash}
    native_manifest = '/work/' + manifest.relative_to(ROOT).as_posix()
    for path in a.screen:
        path = (ROOT / path).resolve(); inputs[str(path)] = sha(path)
        screen = json.loads(path.read_text()); assert screen['status'] == 'measured_raw_not_qualified'
        assert screen['input_sha256'][native_manifest] == manifest_hash, 'Screen used another manifest'
        for name, digest in screen['artifact_sha256'].items():
            item = (path.parent / name).resolve(); item.relative_to(path.parent)
            assert sha(item) == digest, 'Changed physical measurement artifact ' + str(item)
            inputs[str(item)] = digest
    for name, digest in source['production_evidence_sha256'].items():
        item = Path(name); assert sha(item) == digest, 'Changed production proof/map dependency ' + name
        assert name not in inputs or inputs[name] == digest
        inputs[name] = digest
    for name, digest in source['input_sha256'].items():
        item = (ROOT / name).resolve(); assert sha(item) == digest
        assert str(item) not in inputs or inputs[str(item)] == digest
        inputs[str(item)] = digest
    assert all(sha(p) == h for p, h in inputs.items()), 'Binding input changed during validation'
    result = dict(status='pass_diagnostic_source_binding', seconds=time.monotonic() - started,
                  manifest_sha256=manifest_hash, production_dependencies=len(source['production_evidence_sha256']),
                  input_sha256=inputs,
                  scope='Exact source-closure recheck and native measurement artifact binding only. Partial classification and raw physical diagnostics remain unqualified; no reset exception or timing acceptance.')
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({k: result[k] for k in ('status', 'seconds', 'production_dependencies')}))


if __name__ == '__main__': main()
