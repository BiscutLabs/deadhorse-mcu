"""Join the T44 production pin inventory to its post-CTS source-specific checks."""
import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path

from reset_class_b_shadow import physical_source, sha


def load(path):
    return json.loads(path.read_text())


def table(directory, artifact_hashes, relative):
    path = directory / relative
    if sha(path) != artifact_hashes[relative]:
        raise ValueError('Timing report differs from shadow receipt: ' + relative)
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream, delimiter='\t'))


def unique(rows, keys):
    result = {}
    for row in rows:
        key = tuple(row[k] for k in keys)
        if key in result:
            raise ValueError(f'Duplicate contribution: {key}')
        result[key] = row
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('manifest', 'inventory', 'binding', 'shadow', 'controls', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    files = {name: path.resolve() for name, path in vars(args).items() if name != 'output'}
    pins = load(files['manifest'])['rows']
    inventory = load(files['inventory'])
    binding = load(files['binding'])
    shadow = load(files['shadow'])
    controls = load(files['controls'])
    hashes = {name: sha(path) for name, path in files.items()}
    if (controls['status'] != 'pass' or controls['odb'] != binding['odb_sha256'] or
            any(controls[name] != hashes[name] for name in ('manifest', 'binding', 'shadow')) or
            hashes['inventory'] not in binding['input_sha256'].values() or
            binding['status'] != 'verified physical class B topology' or
            shadow['status'] != 'pass scoped class B shadow replay'):
        raise ValueError('Inconsistent production or timing receipts')
    direct = {end for end, row in pins.items() if row['classification'] == 'C'}
    if (len(direct) != controls['checked'] or
            set(pins) - direct != {row['end'] for row in inventory['pairs']}):
        raise ValueError('Incomplete reset-pin coverage')
    eligible = unique(binding['pairs'], ('physical', 'end'))
    contributions = {}
    for row in inventory['pairs']:
        start, end = physical_source(row['start']), row['end']
        key = (start, end)
        category = row['category']
        if category in ('foreign', 'input'):
            bound = eligible.get(key)
            if not bound or any(bound[k] != row[k] for k in row):
                raise ValueError(f'Unqualified class B source {key}')
            treatment = {'analog_por_supplyReset_n': 'no modeled launch',
                         'porBypass': 'static strap timed'}.get(row['start'], 'shadow exception')
            classification = 'B'
        elif category == 'same-domain':
            classification, treatment = 'C', 'timed'
        elif category == 'functional-event':
            classification, treatment = 'GPIO event', 'timed'
        else:
            raise ValueError(f'Unexpected source category {category}')
        if key in contributions:
            raise ValueError(f'Ambiguous contribution {key}')
        contributions[key] = dict(end=end, start=start, release_class=classification, treatment=treatment)
    if set(eligible) != {k for k, r in contributions.items() if r['release_class'] == 'B'}:
        raise ValueError('Class B inventory differs from physical stage binding')
    checks = ('recovery', 'removal')
    modes = ('ss-rc', 'ss-external', 'ff-rc', 'ff-external')
    if set(shadow['results']) != set(modes):
        raise ValueError('Incomplete corner and mode coverage')
    direct_rows = {end: dict(end=end, start='i_chip_core.soc.' + '/'.join(pins[end]['origin']),
                             release_class='C', treatment='timed') for end in direct}
    for mode in modes:
        def measured(name):
            return table(files['shadow'].parent, shadow['artifacts'], f'{mode}/after/{name}.tsv')
        ordinary = unique([r for r in measured('checks') if r['group'] == 'C'], ('end', 'role'))
        if set(ordinary) != {(end, role) for end in direct for role in checks}:
            raise ValueError(f'Incomplete direct release checks in {mode}')
        for (end, role), result in ordinary.items():
            row = direct_rows[end]
            if row['start'] != result['start']:
                raise ValueError(f'Direct release differs from mapped origin at {end}')
            row[f'{mode} {role}'] = result['slack_ns']
        measured_pairs = unique(measured('contributions'), ('start', 'end', 'role'))
        for key, row in contributions.items():
            for role in checks:
                result = measured_pairs.pop((*key, role), None)
                untimed = row['treatment'] in ('shadow exception', 'no modeled launch')
                if (result is None) != untimed:
                    raise ValueError(f'Unexpected STA coverage {mode} {key} {role}')
                if result is not None and not math.isfinite(float(result['slack'])):
                    raise ValueError(f'Non-finite STA value {mode} {key} {role}')
                row[f'{mode} {role}'] = '' if untimed else result['slack']
        if measured_pairs:
            raise ValueError(f'Extra timing paths in {mode}')
    rows = sorted([*direct_rows.values(), *contributions.values()], key=lambda r: (r['end'], r['start']))
    class_c = [row for row in rows if row['release_class'] == 'C']
    timing = {}
    for mode in modes:
        for role in checks:
            column = f'{mode} {role}'
            paths = [(float(row[column]), row['start'], row['end']) for row in class_c]
            if not all(math.isfinite(slack) for slack, _, _ in paths):
                raise ValueError(f'Non-finite class C slack for {column}')
            slack, start, end = min(paths)
            timing[column] = dict(worst_slack_ns=slack, start=start, end=end,
                                  failing_endpoints=len({pin for value, _, pin in paths if value < 0}))
    out = args.output.resolve()
    out.relative_to(Path(__file__).resolve().parents[2] / 'build')
    out.mkdir(parents=True, exist_ok=False)
    output = out / 'release-contributions.tsv'
    with output.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter='\t')
        writer.writeheader()
        writer.writerows(rows)
    result = dict(scope='Production functional-mode release contributions. Assertion is asynchronous.',
                  inputs=hashes, odb=controls['odb'], pin_count=len(pins), contribution_count=len(rows),
                  treatments=dict(Counter(r['treatment'] for r in rows)), class_c=timing,
                  table_sha256=sha(output))
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(f"Joined {len(rows)} release contributions across {len(pins)} physical pins")


if __name__ == '__main__':
    main()
