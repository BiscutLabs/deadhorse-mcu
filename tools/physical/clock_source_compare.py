"""Compare source-mode timing to the matched compact CTS baseline, including pad paths."""
import argparse
from collections import Counter
import csv
import hashlib
import itertools
import json
import math
from pathlib import Path
import re

from chip_constraints import sha

DOMAINS = ('main','aon','tck','usb')
CATEGORIES = ('register','input','output','pad_to_pad')
CHECKS = ('recovery','removal','max_slew','max_capacitance','max_fanout',
          'min_pulse_width','min_period','clock_gating_setup','clock_gating_hold')
KEYS = ('launch','capture','category','check','role','endpoint')


def read_rows(path):
    result = {}
    counts = Counter()
    with path.open() as f:
        for row in csv.DictReader(f, delimiter='\t'):
            category = row['category']
            if (category not in CATEGORIES or row['launch'] not in DOMAINS or row['capture'] not in DOMAINS
                    or row['check'] not in ('min','max')):
                raise ValueError('Unexpected timing category or domain')
            at_pad = lambda k: row[k].startswith(('input_PAD[','bidir_PAD[','rst_n_PAD'))
            if at_pad('start') != (category in ('input','pad_to_pad')) or at_pad('endpoint') != (category in ('output','pad_to_pad')):
                raise ValueError('Endpoint classification differs from reported terminals')
            key = tuple(row[k] for k in KEYS)
            slack = float(row['slack_ns'])
            if key in result or not math.isfinite(slack):
                raise ValueError('Duplicate check or invalid slack: ' + str(key))
            result[key] = (slack,row['start'])
            counts[tuple(row[k] for k in KEYS[:4])] += 1
    if any(not any(k[2] == category for k in result) for category in CATEGORIES):
        raise ValueError('Missing whole timing category')
    return result,counts


def violated(report):
    result = {}
    for line in report.read_text().splitlines():
        if '(VIOLATED)' not in line:
            continue
        m = re.fullmatch(r'\s*(.*?)\s+[-+.\d]+\s+[-+.\d]+\s+([-+.\d]+)\s+\(VIOLATED\)\s*',line)
        if m:
            label, slack = m.group(1).strip(), float(m.group(2))
        else:
            # Pinned OpenSTA leaves some integer fanout slack fields blank.
            m = re.fullmatch(r'\s*(\S+)\s+(\d+)\s+(\d+)\s+\(VIOLATED\)\s*',line)
            if not m or report.stem != 'max_fanout':
                raise ValueError('Unrecognized violation: '+line)
            label, slack = m.group(1), int(m.group(2))-int(m.group(3))
            if slack >= 0:
                raise ValueError('Inconsistent fanout violation: '+line)
        result[label] = min(slack,result.get(label,slack))
    return result


def clock_edges(path):
    result = {}
    for part in re.split(r'^SOURCE_(?:PATH|SLEW) ',path.read_text(),flags=re.M):
        header = part.splitlines()[0].split()
        if len(header) != 3 or header[1] not in ('min','max'):
            continue
        name, mode, edge = header
        marker = re.compile(r'[\^v] ' + re.escape(name) + r' \(')
        matched = [s for s in part.splitlines() if marker.search(s)]
        if len(matched) != 1:
            raise ValueError('Missing or multiple path points for '+name)
        values = re.findall(r'[-+]?\d+\.\d+',matched[0].split(name)[0])
        slew, _, arrival = map(float, values[-3:])
        result.setdefault(name,{})[mode+'_'+edge] = dict(arrival_ns=arrival,slew_ns=slew,
            insertion_ns=arrival-(1000/96 if edge=='fall' else 0))
    for edges in result.values():
        if len(edges)!=4:
            raise ValueError('Missing rise/fall min/max path')
        edges['minimum_high_ns'] = edges['min_fall']['arrival_ns'] - edges['max_rise']['arrival_ns']
        edges['minimum_low_ns'] = 1000/48 + edges['min_rise']['arrival_ns'] - edges['max_fall']['arrival_ns']
    if not result:
        raise ValueError('No clock insertion/edge evidence')
    return result


def measurement(root, source, mode, corner, expected_odb):
    receipt = json.loads((root/'result.json').read_bytes())
    expected = 'max_ss_125C_3v00' if corner=='ss' else 'min_ff_n40C_3v60'
    if receipt['status']!='pass' or receipt['modes'][mode]['corner']!=expected:
        raise ValueError('Unqualified clock audit or mismatched corner')
    databases = [digest for name, digest in receipt['input_sha256'].items() if name.endswith('.odb')]
    if databases != [expected_odb]:
        raise ValueError('Clock audit did not read the selected layout')
    d = root/mode
    paths = [d/'register-paths.tsv',d/'audit.log',d/'applied.sdc',*[d/(k+'.rpt') for k in CHECKS]]
    for path in paths:
        if sha(path)!=receipt['artifact_sha256'][path.relative_to(root).as_posix()]:
            raise ValueError('STA report changed: '+str(path))
    applied = paths[2].read_text().splitlines()
    usb = [line for line in applied if line.startswith('create_clock -name usb ')]
    strap = [line for line in applied if 'set_case_analysis' in line and 'analog_PAD[1]' in line]
    port = 'analog_PAD[0]' if source == 'backup' else 'clk_PAD'
    expected_strap = [] if source == 'baseline' else [
        f'set_case_analysis {int(source=="backup")} [get_ports {{analog_PAD[1]}}]']
    if len(usb) != 1 or not usb[0].endswith(f'[get_ports {{{port}}}]') or strap != expected_strap:
        raise ValueError('Executed SDC differs from the named source')
    canonical = [line for line in applied if line.strip() and not line.startswith('#')]
    if 'set_input_transition 0.1500 [get_ports {clk_PAD}]' not in canonical:
        raise ValueError('Missing matched primary-pad transition')
    if source != 'baseline':
        inactive = 'clk_PAD' if source == 'backup' else 'analog_PAD[0]'
        extras = [*expected_strap, f'create_clock -name unselected -period 20.8333 [get_ports {{{inactive}}}]',
                  'set_clock_transition 0.1500 [get_clocks {unselected}]',
                  'set_clock_uncertainty 0.2500 unselected', 'set_propagated_clock [get_clocks {unselected}]',
                  'set_input_transition 0.1500 [get_ports {analog_PAD[0]}]']
        for line in extras:
            canonical.remove(line)
        canonical = [line.replace('[get_ports {analog_PAD[0]}]', '[get_ports {clk_PAD}]')
                     if line.startswith(('create_clock -name usb ', 'create_generated_clock -name main '))
                     else line for line in canonical]
    envelope = hashlib.sha256('\n'.join(canonical).encode()).hexdigest()
    rows,counts = read_rows(paths[0])
    return rows, counts, {k:violated(d/(k+'.rpt')) for k in CHECKS}, clock_edges(paths[1]), envelope


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runs',required=True,help='Audit directory template containing {source} and {corner}')
    p.add_argument('--eco',type=Path,required=True,help='Qualified physical ECO receipt directory')
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    results={}
    eco = json.loads((a.eco/'result.json').read_bytes())
    if sha(a.eco/'chip_top.odb') != eco['odb_sha256']:
        raise ValueError('Physical ECO receipt differs from the supplied layout')
    negatives = []
    for corner, mode in itertools.product(('ss','ff'),('rc','external')):
        def audit(source):
            return Path(a.runs.format(source=source,corner=corner))/'audit'
        base,counts,old_checks,baseline_edges,envelope=measurement(audit('baseline'),'baseline',mode,corner,eco['parent_odb_sha256'])
        for source in ('primary','backup'):
            rows,actual,checks,edges,actual_envelope=measurement(audit(source),source,mode,corner,eco['odb_sha256'])
            if envelope != actual_envelope:
                raise ValueError('Applied constraints differ outside the approved clock-source changes')
            if rows.keys()!=base.keys() or actual!=counts:
                raise ValueError('Timed endpoint coverage differs from matched parent')
            changes=[dict(zip(KEYS,key),baseline_ns=base[key][0],candidate_ns=value,
                          baseline_start=base[key][1],candidate_start=start,
                          cross_clock=key[0]!=key[1]) for key,(value,start) in rows.items() if base[key][0]>=0>value]
            data_summary = {}
            for kind in ('min','max'):
                paired = [(base[k][0],value[0]) for k,value in rows.items() if k[3] == kind]
                data_summary[kind] = dict(parent_negative=sum(old < 0 for old,_ in paired),
                    candidate_negative=sum(new < 0 for _,new in paired),
                    parent_worst_ns=min(old for old,_ in paired),
                    candidate_worst_ns=min(new for _,new in paired),
                    inherited_worsened=sum(new < old < 0 for old,new in paired))
            for key, (slack, start) in sorted(rows.items()):
                old, old_start = base[key]
                if min(old, slack) < 0:
                    status = 'cleared' if slack >= 0 else 'new' if old >= 0 else 'inherited'
                    negatives.append((corner,source,mode,*key,old_start,start,old,slack,status))
            inventory={}
            for kind, pins in checks.items():
                old=old_checks[kind]
                inventory[kind]=dict(parent=len(old),candidate=len(pins),new={n:pins[n] for n in sorted(pins.keys()-old.keys())},
                    cleared={n:old[n] for n in sorted(old.keys()-pins.keys())},
                    slack_unit={'max_fanout':'loads','max_capacitance':'pF'}.get(kind,'ns'),
                    parent_worst=min(old.values(),default=None),candidate_worst=min(pins.values(),default=None))
            coverage={'/'.join(k):counts[k] for k in itertools.product(DOMAINS,DOMAINS,CATEGORIES,('min','max'))}
            key='/'.join((corner,source,mode))
            results[key]=dict(audit_receipt_sha256=sha(audit(source)/'result.json'),
                baseline_receipt_sha256=sha(audit('baseline')/'result.json'),matched_constraint_sha256=envelope,
                rows=len(rows),coverage=coverage,
                new_negative=sorted(changes,key=lambda r:r['candidate_ns']),data=data_summary,checks=inventory,
                baseline_edges=baseline_edges,edges=edges)
            print(key,'rows',len(rows),'new setup/hold',len(changes),
                  'new other violations',sum(len(r['new']) for r in inventory.values()))
    a.output.resolve().relative_to(Path(__file__).resolve().parents[2]/'build')
    a.output.mkdir(parents=True,exist_ok=False)
    (a.output/'result.json').write_text(json.dumps(results,indent=2)+'\n')
    with (a.output/'negative-endpoints.tsv').open('w',newline='') as f:
        writer = csv.writer(f, delimiter='\t',lineterminator='\n')
        writer.writerow(('corner','source','aon_mode',*KEYS,'baseline_start','candidate_start',
                         'baseline_ns','candidate_ns','status'))
        writer.writerows(negatives)
    return int(any(v['new_negative'] or any(r['new'] for r in v['checks'].values()) for v in results.values()))


if __name__=='__main__':
    raise SystemExit(main())
