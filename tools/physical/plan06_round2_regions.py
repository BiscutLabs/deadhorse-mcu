"""Bind non-USB final release flops and actual local loads before global placement."""
import argparse
from collections import defaultdict, deque
import json
import math
from pathlib import Path
import re
from statistics import median
import sys
import odb

ROOT = next(p for p in Path(__file__).resolve().parents if (p/'hw/top/reference/soc.yaml').is_file())
sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,str(ROOT/'hw/top/reference/measurements'))
import t44_usb_placement as usb
from plan06_round2_prepare import BASE, T45, load, require, save, sha


def box(obj):
    return (obj.xMin(), obj.yMin(), obj.xMax(), obj.yMax())


def overlap(a,b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def center(inst):
    x,y,xx,yy=box(inst.getBBox())
    return ((x+xx)//2,(y+yy)//2)


def db_at(path):
    db=odb.dbDatabase.create()
    odb.read_db(db,str(path))
    return db,db.getChip().getBlock()


def graph_leaves(module):
    dist=ROOT/'build/t44/handoff-distributed01'
    bind=load(dist/'distribution-binding.json')
    rep=load(dist/'replication.json')
    for name in ('distribution-binding.json','replication.json'):
        require(sha(dist/name)==load(dist/'result.json')['reset_distribution']['artifact_sha256'][name], 'Changed leaf proof '+name)
    proto={v['stages'][-1] for v in bind['instances'] if 'subsystem.usb.' not in v['instance']}
    leaves=sorted('i_chip_core.soc.'+n for n in proto|{v['name'] for v in rep['copies'] if v['original'] in proto})
    loads=defaultdict(list)
    cells=module['cells']
    for n,c in cells.items():
        for p,bits in c['connections'].items():
            if c['port_directions'][p]=='input':
                for bit in bits:
                    loads[bit].append((n,p))
    result={}
    for leaf in leaves:
        queue=deque(cells[leaf]['connections']['Q'])
        sinks=set()
        seen=set()
        while queue:
            bit=queue.popleft()
            if bit in seen:continue
            seen.add(bit)
            for name,pin in loads[bit]:
                c=cells[name]
                if pin in ('RN','SN','SETN'):
                    sinks.add(name)
                elif re.fullmatch(r'gf180mcu_fd_sc_mcu7t5v0__(?:buf|clkbuf|inv|clkinv|dlyb|dlyc)_\d+',c['type']):
                    queue.extend(v for p,bs in c['connections'].items() if c['port_directions'][p]=='output' for v in bs)
        require(sinks, 'Leaf lacks a buffer-traceable physical reset pin: '+leaf)
        result[leaf]=sorted(sinks)
    return result


def write_regions(block,old,loads,usb_names,output,density,preflight=False):
    protected=box(block.findRegion(usb.GROUP).getBoundaries()[0])
    rowlist=list(block.getRows())
    require(rowlist,'Floorplan has no cut rows')
    pitch=rowlist[0].getSpacing()
    height=rowlist[0].getSite().getHeight()
    x0,y0,x1,y1=box(block.getCoreArea())
    nx=(x1-x0)//pitch
    ny=(y1-y0)//height
    grid=[bytearray(nx) for _ in range(ny)]
    for row in rowlist:
        x,y,X,Y=box(row.getBBox())
        require((x-x0)%pitch==0 and (y-y0)%height==0 and Y-y==height,'Unexpected placement rows')
        grid[(y-y0)//height][(x-x0)//pitch:(X-x0)//pitch]=b'\x01'*((X-x)//pitch)
    hard=[bytearray(row) for row in grid]
    def forbid(bounds,structural=True):
        x,y,X,Y=bounds
        a,b=max(0,(x-x0)//pitch),min(nx,-((x0-X)//pitch))
        if b>a:
            for j in range(max(0,(y-y0)//height),min(ny,-((y0-Y)//height))):
                grid[j][a:b]=bytes(b-a)
                if structural:hard[j][a:b]=bytes(b-a)
    forbid(protected)
    for b in block.getBlockages(): forbid(box(b.getBBox()))
    for inst in block.getInsts():
        if str(inst.getPlacementStatus()) in ('LOCKED','FIRM','COVER') or str(inst.getMaster().getType())=='BLOCK':
            # Existing tap/endcap sites may lie inside a group box just as in
            # T44's USB box. Deduct their exact capacity; macros remain excluded.
            forbid(box(inst.getBBox()),str(inst.getMaster().getType())=='BLOCK')
    all_sinks=[n for sinks in loads.values() for n in sinks]
    require(len(all_sinks)==len(set(all_sinks)) and not (set(all_sinks)&(set(usb_names)|set(loads))),
            'An actual sink is shared; resolve its placement before application')
    require(0<density<1,'Invalid target density')
    records={}
    for leaf, sinks in sorted(loads.items(),key=lambda item:(-len(item[1]),item[0])):
        reference={n:old.findInst(n) for n in sinks}
        require(all(i and i.isPlaced() for i in reference.values()),'Missing measured sink for '+leaf)
        coords={n:center(i) for n,i in reference.items()}
        cx,cy=[median(pt[i] for pt in coords.values()) for i in (0,1)]
        members=[block.findInst(n) for n in [leaf,*sinks]]
        require(all(m and not m.getGroup() for m in members),'Prior group membership')
        require(all(m.getMaster().getHeight()==height for m in members),'Multiheight reset group')
        widths=[math.ceil(m.getMaster().getWidth()/pitch)+4 for m in members]
        sites=math.ceil(sum(widths)/density)
        # Search a slightly larger box to allow for the real periodic fixed taps.
        candidate_sites=math.ceil(sites*1.25)
        h=max(3,math.ceil(math.sqrt(candidate_sites*pitch/height)))
        w=max(max(widths), math.ceil(candidate_sites/h))
        # Require a demonstrable row packing as well as total capacity.
        rows=[w]*h
        for item in sorted(widths,reverse=True):
            row=next((i for i,space in enumerate(rows) if space>=item),None)
            require(row is not None,'Region cannot legalize all padded members')
            rows[row]-=item
        xm=int((cx-x0)//pitch)-w//2;ym=int((cy-y0)//height)-h//2
        def capacity(a,j):
            free_sites=0;segments=[]
            for row in grid[j:j+h]:
                runs=[len(v) for v in row[a:a+w].split(b'\x00') if v]
                free_sites+=sum(runs);segments.extend(runs)
            if free_sites<sites:return 0
            for width in sorted(widths,reverse=True):
                i=next((i for i,z in enumerate(segments) if z>=width),None)
                if i is None:return 0
                segments[i]-=width
            return free_sites
        best=None
        for j in sorted(range(0,ny-h+1),key=lambda k:abs(k-ym)):
            dy=abs(j-ym)*height
            if best and dy>best[0]:break
            near=min(nx-w,max(0,xm))
            row=hard[j]; needle=b'\x01'*w
            # Search actual uninterrupted sites on either side of the neighborhood.
            for direction in (-1,1):
                pos=near
                while 0<=pos<=nx-w:
                    a=(row.rfind(needle,0,pos+w) if direction<0 else row.find(needle,pos))
                    if a<0:break
                    dist=dy+abs(a-xm)*pitch
                    if best and dist>=best[0]:break
                    if all(part.count(1,a,a+w)==w for part in hard[j+1:j+h]) and (free_sites:=capacity(a,j)):
                        best=(dist,a,j,free_sites);break
                    pos=a+direction
        require(best,'No legal local fence for '+leaf)
        _,a,j,free_sites=best
        bounds=(x0+a*pitch,y0+j*height,x0+(a+w)*pitch,y0+(j+h)*height)
        forbid(bounds)
        name='p06_reset_'+str(len(records))
        if not preflight:
            reg=odb.dbRegion_create(block,name);reg.setRegionType('EXCLUSIVE')
            odb.dbBox_create(reg,*bounds)
            grp=odb.dbGroup_create(block,name);reg.addGroup(grp)
            for m in members: grp.addInst(m)
        records[name]=dict(leaf=leaf,bounds=bounds,actual_reset_sinks=sinks,unblocked_sites=free_sites,
            padded_cell_sites=sum(widths),max_distance_dbu=(bounds[2]-bounds[0])+(bounds[3]-bounds[1]),
            sink_median_dbu=[cx,cy],group_center_offset_dbu=best[0])
    save(output/'nonusb.json',records)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('operation',choices=['attach','verify','preflight'])
    for n in ('state','inputs','output'):ap.add_argument('--'+n,type=Path,required=True)
    ap.add_argument('--manifest',type=Path)
    a=ap.parse_args()
    a.output.resolve().relative_to(ROOT/'build')
    a.output.mkdir(exist_ok=False,parents=True)
    cfg=load(a.inputs/'config.json');prep=load(a.inputs/'prepared.json')
    state=load(a.state);source=Path(state['odb']);preflight=a.operation=='preflight'
    if not preflight:
        require(sha(Path(state['json_h']))==prep['artifacts']['mapped.json'],'State uses other input mapping')
    db,b=db_at(source)
    # Mandatory SRAM/analog power-via attach is verified in the actual post-PDN DB.
    hooks=cfg['PDN_MACRO_CONNECTIONS']
    for hook in hooks:
        n,p,g,pp,pg=hook.split()
        inst=b.findInst(n)
        require(inst and all(inst.findITerm(pin).getNet().getName()==net for pin,net in ((pp,p),(pg,g))), 'Bad macro PG hook '+n)
    require(len(hooks)==22,'Missing SRAM/analog power hooks')
    names, states, design=usb.inventory(BASE,ROOT/'build/t44/usb-regional-map03')
    types={n:c['type'] for n,c in design['cells'].items()}
    placed=a.operation=='verify'
    distances={}
    if not placed:
        if not preflight:usb.attach(b,list(usb.COMPACT_USB_BOUNDS),names)
        ref=T45/'compact-short-root03/chip_top.odb'
        require(sha(ref)==load(T45/'compact-short-root03/result.json')['odb_sha256'],'Bad geometry source')
        if preflight:require(sha(source)==sha(ref),'Capacity preflight requires measured compact baseline')
        refdb,old=db_at(ref)
        write_regions(b,old,graph_leaves(design),names,a.output,float(cfg['PL_TARGET_DENSITY_PCT'])/100,preflight)
        del old,refdb
    else:
        data=load(a.manifest)
        for name,row in data.items():
            reg=b.findRegion(name);g=b.findGroup(name)
            require(reg and g and g.getRegion().getName()==name and [box(x) for x in reg.getBoundaries()]==[tuple(row['bounds'])],'Lost group '+name)
            members={i.getName():i for i in g.getInsts()}
            actual_distances={}
            for n in [row['leaf'],*row['actual_reset_sinks']]:
                i=members[n]; x,y,X,Y=box(i.getBBox()); xmin,ymin,xmax,ymax=row['bounds']
                require(i.isPlaced() and xmin<=x and ymin<=y and X<=xmax and Y<=ymax,'Escaped local fence '+n)
                if n!=row['leaf']:
                    sx,sy=center(members[row['leaf']]);dx,dy=center(i)
                    distance=abs(sx-dx)+abs(sy-dy)
                    require(distance<=row['max_distance_dbu'],'Out-of-bounds release distance '+n)
                    actual_distances[n]=distance
            distances[row['leaf']]=actual_distances
        save(a.output/'all-sink-distances-dbu.json',distances)
    usb_check=usb.audit(b,list(usb.COMPACT_USB_BOUNDS),names,states,types,placed or preflight)
    if not placed and not preflight:
        target=a.output/'chip_top.odb'; odb.write_db(db,str(target))
        odb.write_def(b,str(a.output/'chip_top.def'))
        state['odb']=str(target);state['def']=str(a.output/'chip_top.def')
    if not preflight:save(a.output/'state_out.json',state)
    save(a.output/'result.json',dict(source_odb=sha(source),groups=len(b.getGroups()),usb=usb_check,pg_hooks=hooks))


if __name__=='__main__':
    main()
