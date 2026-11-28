"""Independent, read-only binding audit for a fast design-regression run."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from formal import PROPERTY_BINDINGS


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def file_binding(root, ident, name, expected):
    row = dict(id=ident, path=name, expected=expected)
    try:
        path = (root / name).resolve()
        path.relative_to(root)
        if not path.is_file():
            return dict(row, status='missing')
        actual = digest(path)
        return dict(row, actual=actual, status='current' if actual == expected else 'stale')
    except (OSError, ValueError) as error:
        return dict(row, status='invalid', detail=str(error))


def vendor_bindings(root):
    folder = Path('hw/vendor/ibex_ref')
    lock = json.loads((root / folder / 'ibex_ref.lock.json').read_bytes())
    # Enumerate every file even when the upstream inventory check stops early.
    for name, entry in lock['files'].items():
        yield file_binding(root, 'vendor-lock:' + name, (folder / name).as_posix(), entry['sha256'])
    result = subprocess.run([sys.executable, str(folder / 'verify_lock.py')], cwd=root,
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    yield dict(id='vendor-lock:manifest', status='current' if result.returncode == 0 else 'invalid',
               detail=result.stdout.strip())


def assertion_bindings(root):
    # The design runner additionally checks the actual assertion inventory
    # before removing any deferred assertion from an active proof model.
    for block, (name, expected) in PROPERTY_BINDINGS.items():
        path = root / name
        row = dict(id='assertion-inventory:' + block, path=name, expected=expected)
        if path.is_file():
            actual = hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest()
            yield dict(row, actual=actual, status='current' if actual == expected else 'stale')
        else:
            yield dict(row, status='missing')


def archived_bindings(root, directory, name, command):
    ident = name + ':archive'
    if not command:
        yield dict(id=ident, status='missing', detail='Design command did not execute')
        return
    argv = command['command']
    child = (root / argv[argv.index('--output') + 1]).resolve()
    child.relative_to(root / 'build')
    if name == 'i2c-host':
        script = 'hw/ip/i2c_host/formal/provenance.py'
        inputs = child / 'formal'
        arguments = ['--formal', str(inputs)]
    else:
        script = 'hw/ip/usb/provenance.py'
        inputs = child / 'emit/usb'
        arguments = ['--emission', str(inputs)]
        if '--acceptance-evidence' in argv:
            arguments.extend(['--acceptance-evidence', argv[argv.index('--acceptance-evidence') + 1]])
    if not inputs.is_dir():
        yield dict(id=ident, status='missing', path=str(inputs.relative_to(root)))
        return
    out = directory / name
    call = [sys.executable, script, *arguments, '--output', str(out.relative_to(root))]
    log = directory / (name + '.log')
    with log.open('w') as stream:
        result = subprocess.run(call, cwd=root, stdout=stream, stderr=subprocess.STDOUT)
    artifact = out / 'result.json'
    if not artifact.is_file():
        yield dict(id=ident, status='invalid', detail='No binding audit receipt',
                   command=call, returncode=result.returncode, log=str(log.relative_to(root)))
        return
    report = json.loads(artifact.read_bytes())
    rows = report['bindings']
    if not isinstance(rows, list) or not rows:
        raise ValueError('Empty binding inventory')
    for index, row in enumerate(rows):
        if (not isinstance(row, dict) or not row.get('id')
                or row.get('status') not in {'current', 'stale', 'missing', 'invalid'}):
            yield dict(id=f'{ident}:row-{index}', status='invalid', detail='Malformed binding')
            continue
        yield dict(row, id=f'{name}:{row["id"]}')
    yield dict(id=ident + ':execution', status='current' if result.returncode == 0 else 'invalid',
               command=call, returncode=result.returncode, receipt=str(artifact.relative_to(root)),
               sha256=digest(artifact), log=str(log.relative_to(root)))


def write_report(root, output, design):
    """The design verdict is final before this report runs; audit errors stay visible."""
    started = time.monotonic()
    stamp = time.time_ns()
    report = dict(design_status=design['status'], commit=design['commit'],
                  started_ns=stamp, bindings=[], status='incomplete')
    rows = report['bindings']
    def collect(label, bindings):
        try:
            rows.extend(bindings)
        except Exception as error:
            rows.append(dict(id=label, status='invalid', detail=str(error)))

    directory = output / 'provenance' / str(stamp)
    try:
        directory.mkdir(parents=True)
        collect('snapshot', (file_binding(root, 'source:' + name, name, expected)
                for name, expected in design['source_sha256'].items()))
        collect('vendor-lock', vendor_bindings(root))
        collect('assertion-inventory', assertion_bindings(root))
        commands = {step['name']: step for step in design['commands']}
        for name, step in commands.items():
            if 'child_receipt' in step:
                child = step['child_receipt']
                rows.append(file_binding(root, 'receipt:' + name, child['path'], child['sha256']))
        for name in ('i2c-host', 'usb'):
            collect(name, archived_bindings(root, directory, name, commands.get(name)))
        report['status'] = 'current' if all(r['status'] == 'current' for r in rows) else 'issues'
    except Exception as error:
        rows.append(dict(id='audit-execution', status='invalid', detail=str(error)))
    report['issues'] = [r['id'] for r in rows if r['status'] != 'current']
    report['seconds'] = time.monotonic() - started
    path = output / 'provenance.json'
    try:
        body = json.dumps(report, indent=2) + '\n'
        (directory / 'result.json').write_text(body)
        path.write_text(body)
        print(f'EVIDENCE {report["status"]}: {len(report["issues"])} binding issues; {path}', flush=True)
    except OSError as error:
        print(f'EVIDENCE report could not be written: {error}', file=sys.stderr, flush=True)
    return report
