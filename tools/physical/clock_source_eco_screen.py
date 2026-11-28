"""Measure one clock/corner on the original compact CTS layout or its qualified ECO."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

from chip_constraints import sha, source_mode_sdc

ROOT = Path(__file__).resolve().parents[2]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--eco', type=Path, required=True)
    p.add_argument('--source', choices=('baseline','primary','backup'), required=True)
    p.add_argument('--corner', choices=('ss','ff'), required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    out = a.output.resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(parents=True, exist_ok=False)
    original = ROOT/'build/t44/regional-flow02'
    stage = original/'runs/compact-cts01/04-openroad-cts'
    baseline = stage/'state_out.json'
    environment = stage/'_env.tcl'
    eco = json.loads((a.eco/'result.json').read_bytes())
    if sha(Path(json.loads(baseline.read_bytes())['odb'])) != eco['parent_odb_sha256']:
        raise ValueError('Physical parent differs from qualified ECO parent')
    source = baseline
    constraints = original
    if a.source != 'baseline':
        source = a.eco/'state.json'
        if sha(Path(json.loads(source.read_bytes())['odb'])) != eco['odb_sha256']:
            raise ValueError('Physical ECO changed')
        constraints = out/'constraints'
        constraints.mkdir()
        parent = json.loads((original/'result.json').read_bytes())
        for path in ('expected-clocks.json','rc.sdc','external.sdc'):
            if sha(original/path) != parent['artifact_sha256'][path]:
                raise ValueError('Compact constraints changed: ' + path)
            if path.endswith('.sdc'):
                (constraints/path).write_text(source_mode_sdc((original/path).read_text(), a.source))
            else:
                shutil.copyfile(original/path, constraints/path)
        (constraints/'result.json').write_text(json.dumps(dict(high_frequency_source=a.source,
            source_mux='t45_source_mux', parent_receipt_sha256=sha(original/'result.json'),
            eco_sha256=eco['odb_sha256'],artifact_sha256={q.name:sha(q) for q in constraints.iterdir()}),indent=2)+'\n')
    command = [sys.executable, str(ROOT/'tools/physical/chip_clock_audit.py'), '--state', str(source),
               '--environment',str(environment), '--constraints',str(constraints), '--corner',
               'max_ss_125C_3v00' if a.corner=='ss' else 'min_ff_n40C_3v60',
               '--source-tree-pin','clkbuf_1_0_0_i_chip_core.soc.oscIn/I','--output',str(out/'audit')]
    (out/'command.json').write_text(json.dumps(command,indent=2)+'\n')
    subprocess.run(command, check=True, cwd=ROOT)


if __name__ == '__main__':
    main()
