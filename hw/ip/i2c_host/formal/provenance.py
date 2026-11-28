"""Audit each retained T17 timeout against the freshly emitted job, without a solver."""
import argparse
import hashlib
import json
from pathlib import Path

from check import DEFERRED_IDS, ROOT
from deferred import authenticate, digest, load_policy


def audit(formal):
    policy = load_policy(Path(__file__).with_name('deferrals.json'), DEFERRED_IDS)
    if set(policy) != DEFERRED_IDS:
        raise ValueError('Missing entries from the eight approved T17 deferrals')
    result = json.loads((formal/'result.json').read_text())
    bindings = []
    for ident in sorted(DEFERRED_IDS):
        _, role, variant = ident.lower().split('-')
        entry = policy[ident]
        try:
            rows = [r for r in result['cases'][role]['jobs'] if r['id'] == ident]
            if len(rows) != 1 or rows[0].get('status') != 'deferred_unproved':
                raise ValueError('Missing unique deferred job in fresh formal receipt')
            row = rows[0]
            files = {p.name:p for p in (formal/role/'emit'/variant).glob('*.sv')}
            hashes = {name:digest(path) for name,path in files.items()}
            if hashes != row['source_sha256']:
                raise ValueError('Fresh formal receipt differs from its emitted HDL')
            script = (formal/role/(variant+'.sby')).read_text().split('\n[files]\n')
            if (len(script)!=2 or
                hashlib.sha256(script[0].encode()).hexdigest()!=row['identity']['flow_sha256'] or
                [Path(s).resolve() for s in script[1].splitlines()]!=sorted(p.resolve() for p in files.values())):
                raise ValueError('Current job file differs from its emitted model/job identity')
            bound = authenticate(entry, row['identity'], hashes, ROOT, ROOT/'tools/env/lock.json', files)
            bindings.append(dict(id=ident,status='current',detail=bound))
        except (OSError, KeyError, ValueError) as exc:
            bindings.append(dict(id=ident,status='stale',detail=str(exc)))
        for name, record in entry['provenance'].items():
            path = (ROOT/record['path']).resolve()
            path.relative_to(ROOT/'build')
            observed = digest(path) if path.is_file() else None
            bindings.append(dict(id=f'{ident}/{name}',expected=record['sha256'],observed=observed,
                                 status='missing' if observed is None else 'current' if observed==record['sha256'] else 'stale',
                                 detail=record['path']))
    return bindings


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--formal', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.formal.resolve().relative_to(ROOT/'build')
    args.output.resolve().relative_to(ROOT/'build')
    args.output.mkdir(parents=True, exist_ok=False)
    try:
        rows = audit(args.formal)
    except (ValueError, KeyError, OSError) as exc:
        rows = [dict(id='T17-inventory',status='invalid',detail=str(exc))]
    (args.output/'result.json').write_text(json.dumps(dict(bindings=rows),indent=2)+'\n')
