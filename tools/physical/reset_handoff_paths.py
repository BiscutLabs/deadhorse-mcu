"""Require both timing checks on both legs of each source-bound main handoff."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def observations(checks, edges):
    found = {}
    for row in checks:
        if row['group'] != 'C' or row['end'] not in edges:
            continue
        cohort, leg, source = edges[row['end']]
        if row['start'] != source:
            raise ValueError(f"Wrong source for {row['end']}")
        role = row['role']
        if (row['polarity'], role) not in {('min_rise', 'removal'), ('max_rise', 'recovery')}:
            raise ValueError(f"Unexpected timing check {row}")
        key = row['end'], role
        slack = float(row['slack_ns'])
        if key in found or not math.isfinite(slack):
            raise ValueError(f"Invalid or duplicate timing check {key}")
        found[key] = dict(row, cohort=cohort, leg=leg, slack_ns=slack)
    if set(found) != {(end, role) for end in edges for role in ('recovery', 'removal')}:
        raise ValueError('Missing handoff timing check')
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--binding', type=Path, required=True)
    parser.add_argument('--screen', type=Path, required=True, action='append')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    out = (ROOT / args.output).resolve()
    out.relative_to(ROOT / 'build')
    out.mkdir(parents=True, exist_ok=False)
    files = {}

    def load(path, expected=None):
        path = (ROOT / path).resolve()
        value = digest(path)
        if expected is not None and expected != value:
            raise ValueError(f'Hash mismatch {path}')
        files[str(path)] = value
        return path

    binding = json.loads(load(args.binding).read_text())
    assert binding['status'] == 'pass_diagnostic_source_binding'
    manifest = json.loads(load(args.manifest, binding['manifest_sha256']).read_text())
    edges = {}
    handoffs = manifest['main_handoffs']
    assert set(handoffs) == {'cold', 'warm'}
    for cohort, item in handoffs.items():
        hand = item['handoff']
        edges[hand+'/RN'] = cohort, 'root to handoff', item['root']
        assert item['sinks']
        for end in item['sinks']:
            assert end not in edges
            edges[end] = cohort, 'handoff to distribution', hand+'/Q'
    for end in edges:
        row = manifest['rows'][end]
        assert row['classification'] == 'C' and row['active_level'] == 0
    runs = {}
    for path in args.screen:
        path = (ROOT / path).resolve()
        screen = json.loads(load(path, binding['input_sha256'][str(path)]).read_text())
        assert screen['status'] == 'measured_raw_not_qualified'
        for mode in ('rc', 'external'):
            rel = mode+'/checks.tsv'
            tab = load(path.parent/rel, screen['artifact_sha256'][rel])
            with tab.open() as stream:
                found = observations(csv.DictReader(stream, delimiter='\t'), edges)
            example = next(iter(found.values()))
            end = example['end']
            pair = [found[end,role] for role in ('removal','recovery')]
            for corrupt in (pair[1:], [dict(pair[0],start='wrong/Q'),pair[1]],
                            [dict(pair[0],polarity='min_fall'),pair[1]]):
                try:
                    observations(corrupt, {end:edges[end]})
                except ValueError:
                    pass
                else:
                    raise AssertionError('Dropped or misbound handoff check accepted')
            worst = {}
            for row in found.values():
                k = f"{row['cohort']}/{row['leg']}/{row['role']}"
                if k not in worst or row['slack_ns'] < worst[k]['slack_ns']:
                    worst[k] = row
            assert len(worst) == 8
            key = screen['corner']+'/'+mode
            assert key not in runs
            runs[key] = dict(checks=len(found), worst=worst,
                             negative=[r for r in found.values() if r['slack_ns'] < 0])
    assert set(runs) == {corner+'/'+mode for corner in ('max_ss_125C_3v00', 'min_ff_n40C_3v60')
                         for mode in ('rc', 'external')}
    load(Path(__file__))
    assert all(digest(Path(p)) == h for p, h in files.items())
    result = dict(status='measured', inputs=files, results=runs,
                  scope='Handoff recovery/removal arcs only, placement-estimated RC.')
    (out/'result.json').write_text(json.dumps(result, indent=2)+'\n')
    print({key:len(v['negative']) for key,v in runs.items()})


if __name__ == '__main__':
    main()
