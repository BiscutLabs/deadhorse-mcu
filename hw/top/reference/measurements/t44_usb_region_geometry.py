"""Extract this T44 USB island's coordinates from its authenticated OpenDB checkpoint."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

import odb

ROOT=Path(__file__).resolve().parents[4]
USB='digital.subsystem.usb.'
CHIP='i_chip_core.soc.'
PARENT='d9ec8ac75adde07a016b284b67c4698ab77753f9aeb991e589361673f7b73584'
MAP_RECEIPT='efd4671f0eabb617981e83b4cee439764dee49be5efae13fa7f1d6853916ea8f'
TSV='56ed14a4bb93ed8fdd8308a13a02ea3b423a278db5ab12d9c938417295974a71'


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def main(out):
    path=ROOT/'build/t44/local-clock-trial02/chip_top.odb'
    mapping=ROOT/'build/t44/handoff-distributed01/result.json'
    if sha(path)!=PARENT or sha(mapping)!=MAP_RECEIPT:
        raise ValueError('Unexpected ODB or parent map')
    aliases=json.loads(mapping.read_text())['replica_renames']
    aliases={v:k for k,v in aliases.items()}
    if aliases!={f'usb_enable_replica_{i}':USB+f'usb_enable_replica_{i}' for i in range(3)}:
        raise ValueError('Wrong cadence aliases')
    db=odb.dbDatabase.create()
    odb.read_db(db,str(path))
    block=db.getChip().getBlock()
    data=[]
    for inst in block.getInsts():
        n=inst.getName()
        if not n.startswith(CHIP):
            continue
        key=n.removeprefix(CHIP)
        if key not in aliases and not key.startswith(USB):
            continue
        box=inst.getBBox()
        data.append((aliases.get(key,key),inst.getMaster().getName(),box.xMin(),box.yMin(),box.xMax(),box.yMax()))
    if len(data)!=len({r[0] for r in data}) or not set(aliases.values())<=set(r[0] for r in data):
        raise ValueError('Duplicate cell or missing cadence replica')
    out=out.resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(parents=True,exist_ok=False)
    with (out/'instances.tsv').open('w',newline='') as stream:
        writer=csv.writer(stream,delimiter='\t')
        writer.writerow(['name','type','xmin','ymin','xmax','ymax'])
        writer.writerows(sorted(data))
    if sha(out/'instances.tsv')!=TSV or block.getDbUnitsPerMicron()!=2000:
        raise ValueError('Geometry does not reproduce the qualified placement')
    (out/'result.json').write_text(json.dumps(dict(odb=PARENT,dbu_per_um=block.getDbUnitsPerMicron(),
        count=len(data),bounds_dbu=[f(r[i] for r in data) for f,indices in ((min,(2,3)),(max,(4,5))) for i in indices],
        tsv_sha256=TSV),indent=2)+'\n')
    print('PASS USB geometry',len(data),TSV)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    main(p.parse_args().output)
