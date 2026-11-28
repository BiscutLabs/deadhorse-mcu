"""Run a standard chip-preparation or STA consumer on a validated T44 regional map."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import sys

from t44_usb_region_map import (BASE,BSTRUCT,CHIP,FIXED,GEOM,ORIGINAL_ODB,ROOT,ROLES,
                                check_hashes,digest,load,logic_functions,require,validate,validate_distribution)


def authenticate(folder):
    folder=folder.resolve()
    folder.relative_to(ROOT/'build')
    receipt=load(folder/'result.json')
    meta=receipt['usb_regional_distribution']
    check_hashes(FIXED)
    require(meta['parent_directory']==str(BASE) and meta['parent_receipt_sha256']==FIXED[BASE/'result.json'],
            'Regional derivative ancestry changed')
    validate_distribution(BASE)
    check_hashes(meta['input_sha256'])
    check_hashes({folder/name:h for name,h in receipt['checkpoint_sha256'].items()})
    require(receipt['mapped_sha256']==digest(folder/'canonical.json') and
            receipt['verilog_sha256']==digest(folder/'mapped.v') and
            receipt['usb_region_members_sha256']==digest(folder/'usb-region-members.json'), 'Consumer artifacts changed')
    # Read the authenticated graph through pinned Yosys independently. A
    # mutually rehashed receipt/Verilog must not bypass pin correspondence.
    with tempfile.TemporaryDirectory(dir=folder.parent) as tempdir:
        tmp=Path(tempdir)
        ys=tmp/'verify.ys'
        ys.write_text(f'read_json {folder}/mapped.json\nwrite_json {tmp}/canonical.json\nwrite_verilog -noattr -noexpr {tmp}/mapped.v\n')
        with (tmp/'verify.log').open('w') as log:
            subprocess.run(['/opt/oss-cad-suite/bin/yosys','-Q','-T','-s',str(ys)],cwd=ROOT,
                           check=True,stdout=log,stderr=subprocess.STDOUT)
        require(digest(tmp/'canonical.json')==receipt['mapped_sha256'] and digest(tmp/'mapped.v')==receipt['verilog_sha256'],
                'Mapped hardware does not reproduce the canonical graph and Verilog')
    parent=load(BASE/'mapped.json')
    design=load(folder/'mapped.json')
    require(parent.keys()==design.keys() and all(parent[k]==design[k] for k in parent if k!='modules') and
            parent['modules'].keys()==design['modules'].keys() and
            all(parent['modules'][k]==design['modules'][k] for k in parent['modules'] if k!='DeadhorseSoc'),
            'Changed model outside the production SoC')
    regions=load(folder/'regions.json')
    groups=regions['groups']
    compact=load(folder/'usb-region-members.json')
    require(compact==dict(new_cells=sorted(regions['origins']),groups=[dict(release=r['leaf'],sinks=r['sinks']) for r in groups],
                parent_region_odb_sha256=FIXED[ORIGINAL_ODB]), 'Changed placement membership')
    binding=load(BASE/'distribution-binding.json')
    releases={row['instance']:row['stages'][1] for row in binding['instances'] if row['instance'] in ROLES}
    require(set(g['role'] for g in groups)==ROLES.keys() and
            all(releases[g['role']]==g['source'] and (g['leaf']==g['source'] or
                regions['origins'][g['leaf']]==g['source']) for g in groups),'Wrong regional release source')
    for role,count in ROLES.items():
        require(sum(len(g['sinks']) for g in groups if g['role']==role)==count, 'Lost reset pins')
    pairs={frozenset((r[k].removeprefix(CHIP),'RN') for k in ('first','second'))
           for r in load(BSTRUCT)['pairs'].values()}
    liberty=ROOT/load(ROOT/'phys/gf180-ws-1x1/block-timing.json')['liberty']
    checks=validate(parent['modules']['DeadhorseSoc'],design['modules']['DeadhorseSoc'],groups,
                    regions['origins'],pairs,logic_functions(liberty))
    require(checks==meta['checks'], 'Regional topology did not reproduce')
    ancestry=load(BASE/'island-preservation.json')
    island=load(folder/'island-preservation.json')
    require(island['reference_sha256']==ancestry['reference_sha256'] and
            island['certificate_sha256']==ancestry['certificate_sha256'] and
            island['parent_island_sha256']==digest(BASE/'island-preservation.json') and
            island['projected_map_sha256']==receipt['mapped_sha256'],'Changed certified island parent or projection')
    return digest(folder/'result.json')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--map',type=Path,required=True)
    p.add_argument('command',choices=('validate','chip','screen'))
    p.add_argument('arguments',nargs=argparse.REMAINDER)
    a=p.parse_args()
    args=a.arguments
    if args[:1]==['--']:
        args=args[1:]
    require(not any(x.split('=')[0] in ('--map','--map-directory') for x in args),'Duplicate map selector')
    before=authenticate(a.map)
    if a.command=='validate':
        require(not args,'Unexpected validation arguments')
    else:
        if a.command=='chip':
            command=[str(ROOT/'tools/physical/chip_prepare.py'),'--map',str(a.map.resolve())]
        else:
            command=[str(Path(__file__).with_name('plan04_screen.py')),'--map-directory',str(a.map.resolve())]
        completed=subprocess.run([sys.executable,*command,*args],cwd=ROOT)
        require(authenticate(a.map)==before,'Mapped input changed during consumer execution')
        completed.check_returncode()
    print('PASS: regional map authenticated',before,flush=True)


if __name__=='__main__':
    main()
