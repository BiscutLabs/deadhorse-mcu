"""Reduce one fresh corner/mode's extracted regional USB reset arc envelope."""
import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path

from t44_usb_region_pulse import ANCHORS, must, read, sha


def direction(value):
    return {'r':'r','f':'f','rise':'r','fall':'f','rising':'r','falling':'f',
            'posedge':'r','negedge':'f','^':'r','v':'f'}[value.lower()]


def edge_window(path, arcs, start):
    current={start:(0.0,0.0)}
    for a,b in zip(path,path[1:]):
        nexts={}
        for i,(early,late) in current.items():
            for j,lo,hi in arcs[a,b,i]:
                x,y=nexts.get(j,(math.inf,-math.inf))
                nexts[j]=(min(x,early+lo),max(y,late+hi))
        current=nexts
    return current


def reduce(top,arcs,slew):
    paths=top['paths']
    limits=top['limits']['ss_125C_3v00' if top['corner'].startswith('max_ss') else 'ff_n40C_3v60']
    widths=[]
    guards=[]
    for endpoint,routes in paths.items():
        master=top['targets'][endpoint]
        req=limits[master+'/'+endpoint.rsplit('/',1)[1]]
        must(min(slew[endpoint][:4])>0 and max(slew[endpoint][:4])<=req['max_transition_ns'],'Receiver slew outside characterized maximum')
        for path in routes:
            # Each physical unate route must transfer both edges. If a gate is
            # held static by another cause these are conditional transfer bounds.
            directions={i:edge_window(path,arcs,i) for i in 'rf'}
            assert_dir,=[i for i in 'rf' if set(directions[i])=={'f'}]
            release_dir,=[i for i in 'rf' if set(directions[i])=={'r'}]
            must(assert_dir!=release_dir,'Non-unate or unmeasured physical route')
            latest=directions[assert_dir]['f'][1]
            earliest=directions[release_dir]['r'][0]
            widths.append(dict(endpoint=endpoint,source=path[0],source_assertion=assert_dir,
                latest_assert_ns=latest,earliest_release_ns=earliest,
                required_at_source_ns=req['minimum_low_ns']+latest-earliest,
                sink_minimum_ns=req['minimum_low_ns']))
        # Compare a common physical parent assertion along the replacement
        # guard and every cause that it can clear asynchronously. Both paths
        # begin at the same Q, so unrelated clock insertion cannot mask a gap.
        def from_parent(leaf):
            rn=leaf.rsplit('/',1)[0]+'/RN'
            [parent_route]=paths[rn]
            return parent_route+[leaf]
        for direct in routes:
            guard=direct[0]
            if guard not in top['members']:
                continue
            entering=from_parent(guard)+direct[1:]
            for withdrawing in routes:
                victim=withdrawing[0].rsplit('/',1)[0]+'/RN'
                if victim not in top['victims']:
                    continue
                [clearing]=paths[victim]
                source_leaf=clearing[0]
                upstream=from_parent(source_leaf)
                # The release and the clearing edge can only be compared from
                # one source. A different independent input has no phase bound.
                must(upstream[0]==entering[0],'Handoff lacks a common physical source')
                leaving=upstream+clearing[1:]+withdrawing
                a=edge_window(entering,arcs,'f')
                b=edge_window(leaving,arcs,'f')
                must(set(a)=={'f'} and set(b)=={'r'},'Wrong physical handoff polarity')
                guards.append(dict(endpoint=endpoint,cause=withdrawing[0],common=entering[0],
                    guard_latest_ns=a['f'][1],cause_removal_earliest_ns=b['r'][0],
                    overlap_margin_ns=b['r'][0]-a['f'][1]))
    must(len(guards)==114,'Unexpected causal handoff inventory')
    return widths,guards


def main(folder):
    top=read(folder/'topology.json')
    must('odb_sha256' in top and 'screen_sha256' in top,'Actual regional physical screen required')
    log=folder/'transfer.log'
    lines=log.read_text().splitlines()
    must(lines.count('T44_USB_PULSE_ARCS_COMPLETE')==1 and not any(x.startswith(('Error:','[ERROR')) for x in lines),
         'Incomplete physical timing run')
    expected={(a,b) for a,b,k in top['edges']}
    arcs=defaultdict(list)
    with (folder/'arcs.tsv').open() as f:
        for row in csv.DictReader(f,delimiter='\t'):
            a,b=row['from'],row['to']
            lo,hi=float(row['early_ns']),float(row['late_ns'])
            must(all(map(math.isfinite,(lo,hi))) and hi>=lo,'Invalid delay envelope')
            arcs[a,b,direction(row['edge_from'])].append((direction(row['edge_to']),lo,hi))
    must({(a,b) for a,b,i in arcs}==expected,'Incomplete arc coverage')
    slew={}
    with (folder/'slew-load.tsv').open() as f:
        for row in csv.DictReader(f,delimiter='\t'):
            pin=row.pop('pin')
            must(pin not in slew,'Repeated electrical pin')
            numbers=list(map(float,row.values()))
            must(len(numbers)==6 and all(math.isfinite(v) and v>=0 for v in numbers),'Invalid slew/load')
            slew[pin]=numbers
    must(set(slew)=={s for pair in expected for s in pair},'Incomplete slew/load coverage')
    widths,guards=reduce(top,arcs,slew)
    receipt=dict(scope='Conditional physical pulse-transfer thresholds at local producer Q, and causal asynchronous handoffs',
        required_widths=widths,causal_handoffs=guards,
        physical_odb_sha256=top['odb_sha256'],inputs={p.name:sha(p) for p in
            [folder/'arcs.tsv',folder/'slew-load.tsv',folder/'transfer.tcl',log,folder/'topology.json',Path(__file__)]},
        unresolved='Raw assertion width and relative arbitrary-source timing are not assumed. A source-Q minimum must be established separately to use each threshold.')
    (folder/'pulse-transfer.json').write_text(json.dumps(receipt,indent=1)+'\n')
    bad=[g for g in guards if g['overlap_margin_ns']<0]
    print(len(widths),'pulse-transfer thresholds;',len(guards),'handoffs;',len(bad),'unqualified')
    must(not bad,'A physically unqualified causal handoff remains')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder',type=Path)
    main(p.parse_args().folder)
