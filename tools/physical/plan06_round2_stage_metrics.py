"""Measure cell footprint and electrical counts on saved states, including a stopped run."""
import fnmatch
from pathlib import Path
import re
import subprocess
import time
from plan06_round2_prepare import ROOT,load,require,save,sha


def run(inputs,output):
    import librelane
    scripts=Path(librelane.__file__).resolve().parent/'scripts'
    # Physical stages, not analysis/checker steps inheriting the same ODB or the
    # million-line raw reports those stages consume.
    stages={'openroad-floorplan','openroad-padring','openroad-generatepdn','openroad-globalplacement',
        'openroad-repairdesignpostgpl','openroad-detailedplacement','openroad-cts',
        'openroad-resizertimingpostcts','openroad-globalrouting','openroad-repairdesignpostgrt',
        'openroad-repairantennas','openroad-resizertimingpostgrt','openroad-detailedrouting','openroad-rcx'}
    out=output/'stage-measurements';out.mkdir()
    cfg=load(inputs/'config.json');result=[];measured={}
    snapshots=sorted(inputs.glob('runs/*/[0-9]*-*'),key=lambda p:p.stat().st_mtime)
    for stage in snapshots:
        label=stage.name.split('-',1)[1] 
        if label not in stages:continue
        row=dict(stage=str(stage),area_mm2=None,electrical={},status='checkpoint unavailable')
        result.append(row)
        state=stage/'state_out.json'
        if not state.exists():continue
        state=load(state)
        if not state.get('odb'):continue
        odb=Path(state['odb']);h=sha(odb);row['odb_sha256']=h
        # Job fails or lib inputs may have changed. Do not reuse another hash.
        key=(h, bool(state.get('spef')), label in ('openroad-floorplan','openroad-padring','openroad-generatepdn'))
        if key in measured:
            row.update(measured[key]);continue
        env=stage/'_env.tcl';q=out/(stage.parent.name+'-'+stage.name);q.mkdir()
        if not env.exists():continue
        for corner in ('max_ss_125C_3v00','min_ff_n40C_3v60'):
            wd=q/corner;wd.mkdir()
            script=wd/'read-only.tcl'
            values=state.get('spef') or {}
            rc=[Path(p) for pat,p in values.items() if fnmatch.fnmatchcase(corner,pat)]
            require(len(rc)<=1,'Ambiguous stage SPEF')
            tpl=f'''set ::env(_TCL_ENV_IN) {{{env}}}
set ::env(SCRIPTS_DIR) {{{scripts}}}
source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 0
set ::env(DEFAULT_CORNER) {corner}
set ::env(_SDC_IN) {{{inputs/'modes/primary-rc-normal-por-normal-boot.sdc'}}}
define_corners {corner}
set libs {{}}
foreach key {{CELL_LIBS PAD_LIBS}} {{
 dict for {{pattern files}} $::env($key) {{if {{[string match $pattern {corner}]}} {{lappend libs {{*}}$files}}}}
}}
dict for {{name macro}} $::env(MACROS) {{
 dict for {{pattern files}} [dict get $macro lib] {{if {{[string match $pattern {corner}]}} {{lappend libs {{*}}$files}}}}
}}
foreach lib [lsort -unique $libs] {{read_liberty -corner {corner} $lib}}
read_db {{{odb}}}
set b [ord::get_db_block]
set units [$b getDbUnitsPerMicron];set logic 0.0;set cells 0
foreach inst [$b getInsts] {{
 set master [$inst getMaster]; set name [$master getName]
 if {{![string match gf180mcu_fd_sc_mcu7t5v0__* $name] ||
      [regexp {{__(?:filltie$|endcap$|fill_|fillcap_)}} $name]}} {{continue}}
 set logic [expr {{$logic+double([$master getWidth()])*[$master getHeight()]}}];incr cells
}}
puts "P06_AREA [expr {{$logic/$units/$units/1000000.0}}] $cells"
read_current_sdc
set_global_vars
source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl
'''
            if rc:tpl+=f'read_spef -corner {corner} {{{rc[0]}}}\nputs P06_RC_extracted\n'
            elif key[-1]:tpl+='puts P06_RC_no_layout_wire_model\n'
            else:tpl+='if {[grt::have_routes]} {estimate_parasitics -global_routing; puts P06_RC_estimated_global} else {estimate_parasitics -placement; puts P06_RC_estimated_placement}\n'
            script.write_text(tpl+f'''foreach electrical {{max_capacitance max_slew max_fanout}} {{
report_check_types -$electrical -violators -format end -no_line_splits -digits 6 > "{wd}/$electrical.rpt"
}}
puts P06_STEP_MEASURED
''')
            cmd=['openroad','-no_init','-threads','2','-exit',str(script)]
            log=wd/'check.log';start=time.monotonic()
            with log.open('x') as stream:
                p=subprocess.run(cmd,stdout=stream,stderr=subprocess.STDOUT,cwd=ROOT)
            raw=log.read_text(); secs=time.monotonic()-start
            item=dict(command=cmd,seconds=secs,log_sha256=sha(log),returncode=p.returncode)
            row['electrical'][corner]=item
            area=re.findall(r'^P06_AREA (\S+) (\d+)$',raw,re.M)
            if area: row['area_mm2']=float(area[0][0]);row['logic_cell_count']=int(area[0][1])
            if p.returncode or 'P06_STEP_MEASURED' not in raw:continue
            item['rc_method']=re.search(r'^P06_RC_(\S+)',raw,re.M)[1]
            item['counts']={}
            for tag in ('max_capacitance','max_slew','max_fanout'):
                f=wd/(tag+'.rpt')
                item['counts'][tag]=sum('(VIOLATED)' in line for line in f.read_text().splitlines())
            if rc:item['spef_sha256']=sha(rc[0])
        row['status']='measured' if row['area_mm2'] is not None and all('counts' in v for v in row['electrical'].values()) and len(row['electrical'])==2 else 'incomplete'
        measured[key]={k:v for k,v in row.items() if k not in ('stage','odb_sha256')}
        save(out/'result.json',result)
    save(out/'result.json',result)
    return result
