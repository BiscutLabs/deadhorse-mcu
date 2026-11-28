"""Collect actual step evidence including failed steps without state_out.json."""
from collections import Counter
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from plan06_round2_prepare import load,save,sha

COUNT_KEYS={'magic':'magic__drc_error__count','klayout':'klayout__drc_error__count',
            'antenna':'klayout__antenna_error__count','lvs':'design__lvs_error__count',
            'detailed_route':'route__drc_errors'}
PRODUCER={'magic':'magic-drc','klayout':'klayout-drc','antenna':'klayout-antenna',
          'lvs':'netgen-lvs','detailed_route':'openroad-detailedrouting'}
GRT_ROW=re.compile(r'^\s*(\S+)\s+(\d+)\s+(\d+)\s+([\d.]+)%\s+(\d+)\s*/\s*(\d+)\s*/\s*(\d+)\s*$')


def congestion(path):
    rows={};errors=[];active=False
    with path.open(errors='replace') as stream:
        for line in stream:
            if 'Final congestion report:' in line:
                active=True; rows={}
            elif active and (m:=GRT_ROW.fullmatch(line)):
                layer,res,demand,util,h,v,total=m.groups()
                rows[layer]=dict(resource=int(res),demand=int(demand),usage_pct=float(util),
                    max_horizontal_overflow=int(h),max_vertical_overflow=int(v),total_overflow=int(total))
                if layer=='Total':active=False
            if re.search(r'\[(?:ERROR|FATAL)\s+(?:GRT|DRT)-',line):
                errors.append(line.strip())
    return dict(source=str(path),sha256=sha(path),layers=rows,errors=errors)


def categories(report):
    rows=Counter()
    for _,item in ET.iterparse(report,events=('end',)):
        if item.tag.endswith('item'):
            category=item.findtext('category')
            if not category: raise ValueError('Missing rule category in '+str(report))
            rows[category]+=int(item.findtext('multiplicity','1'))
            item.clear()
    return dict(rows)


def collect(inputs,output):
    stages=[];evidence={};samples=[];counts={};incomplete=[];sources={}
    for directory in sorted(inputs.glob('runs/*/[0-9]*-*')):
        if not directory.is_dir():continue
        sid=str(directory.relative_to(inputs))
        sfile=directory/'state_out.json'
        state=load(sfile) if sfile.exists() else {}
        raw=directory/'or_metrics_out.json'
        local=load(raw) if raw.exists() else {}
        metrics=state.get('metrics',{}) | local
        sample={k:v for k,v in local.items() if ('__area' in k or
                any(s in k for s in ('max_slew','max_cap','max_fanout','slew_vio','cap_vio','fanout_vio')))}
        cls=['design__instance__area__class:'+c for c in
             ('buffer','clock_buffer','timing_repair_buffer','inverter','clock_inverter','clock_gate_cell','sequential_cell','multi_input_combinational_cell')]
        logic=sum(float(local[k]) for k in cls if k in local)
        stages.append(dict(stage=sid,state='completed' if state else 'incomplete',odb=state.get('odb'),
            stage_local_metrics=sample,reported_logic_classes_um2=logic if any(k in local for k in cls) else None,
            metrics_source=str(raw) if raw.exists() else None,all_state_metrics=state.get('metrics',{}),
            note='State metrics may be inherited. Missing local measurements are unavailable.'))
        if not state: incomplete.append(sid)
        for check,k in COUNT_KEYS.items():
            if directory.name.split('-',1)[1]==PRODUCER[check] and k in metrics:
                value=int(metrics[k])
                if check not in counts or value>counts[check]:
                    counts[check]=value;sources[check]=sid
        focus=any(x in directory.name for x in ('globalrouting','repairdesignpostgrt','resizertimingpostgrt','repairantennas',
            'detailedrouting','checkantennas','-klayout-drc','-magic-drc','antenna','-netgen-lvs','powergridviolations'))
        if focus:
            for log in directory.glob('*.log'):
                if any(x in directory.name for x in ('globalrouting','repairdesignpostgrt','resizertimingpostgrt','repairantennas','detailedrouting')):
                    row=congestion(log)
                    if row['layers'] or row['errors']:samples.append(row)
            raw_reports={}
            for path in sorted((directory/'reports').rglob('*')):
                if not path.is_file():continue
                info={'sha256':sha(path),'bytes':path.stat().st_size}
                if path.suffix=='.lyrdb':info['by_rule']=categories(path)
                elif 'detailed' in directory.name and path.suffix=='.rpt':
                    with path.open(errors='replace') as f:
                        rules=Counter(m.group(1) for s in f if (m:=re.search(r'violation type:\s*(.*)',s,re.I)))
                    if rules:info['by_rule']=dict(rules)
                raw_reports[str(path)]=info
            for p in directory.glob('*.json'):
                if p.name not in ('config.json','state_in.json','state_out.json','or_metrics_out.json') and not p.name.endswith('process_stats.json'):
                    raw_reports[str(p)]=dict(sha256=sha(p),bytes=p.stat().st_size)
            evidence[sid]=dict(counts={k:v for k,v in metrics.items() if any(x in k for x in ('lvs_','antenna','drc','overflow','congest','power_grid'))},reports=raw_reports)
    parsed=[s for s in samples if 'Total' in s['layers']]
    uncategorized=[]
    for check,count in counts.items():
        if count==0:continue
        data=evidence.get(sources[check],{})
        grouped=data.get('counts',{}) if check=='lvs' else {}
        if check=='lvs':grouped={k:v for k,v in grouped.items() if k!='design__lvs_error__count' and v}
        else:
            for name,report in data.get('reports',{}).items():
                if report.get('by_rule'):grouped[name]=report['by_rule']
        if not grouped:uncategorized.append(check)
    result=dict(measurements='Raw pinned step reports; an absent metric is unmeasured',stages=stages,
        incomplete_steps=incomplete,congestion=samples,flow_max_counts=counts,metric_sources=sources,signoff=evidence,
        nonzero_counts_without_rule_breakdown=uncategorized,
        missing_final_counts=sorted(COUNT_KEYS.keys()-counts.keys()),
        reported_overflow=any(s['layers']['Total']['total_overflow'] for s in parsed))
    save(output/'physical-stages.json',result)
    return result
