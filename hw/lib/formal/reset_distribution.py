"""T44 local release depth, equal leaves and actual late-leaf fault."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from tools.formal import prove_block


def main(output):
    out=(ROOT/output).resolve();out.relative_to(ROOT/'build')
    if out.exists():raise ValueError('Refuse to overwrite proof evidence')
    paths=[Path(__file__),ROOT/'hw/lib/formal/ResetDistributionFormal.scala',
           ROOT/'hw/lib/src/main/scala/deadhorse/lib/ResetDistribution.scala',
           ROOT/'tools/formal.py',ROOT/'tools/env/lock.json',ROOT/'build.sbt']
    def hashes():return {p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    sources=hashes()
    result=prove_block('reset_distribution','ResetDistributionFormal','deadhorse.lib.EmitResetDistributionFormal',
        out,5,1,depth=8,cover_engines='btor btormc',negative_engines='btor btormc')
    result['source_sha256']=sources
    result['scope']='Unbounded local edge-count and same-depth clone equality; between-edge assertion also tested in simulation. No metastability or physical timing claim.'
    if sources!=hashes():result.update(status='failed',error='Sources changed during proof')
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    return result['status']=='pass'


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True)
    sys.exit(0 if main(p.parse_args().output) else 1)
