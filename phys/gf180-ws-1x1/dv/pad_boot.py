"""Production pad path to real ROM UART recovery, existing analog-model fixture."""
import argparse,hashlib,json,pathlib,re,subprocess,sys,time
from concurrent.futures import ThreadPoolExecutor
ROOT=pathlib.Path(__file__).resolve().parents[3];HERE=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'dv/soc/boot'))
from wire_protocol import request,replies
from pad_model import prepare
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 p=argparse.ArgumentParser();p.add_argument('--chip',required=True);p.add_argument('--output',required=True)
 p.add_argument('--application-flash',type=pathlib.Path,help='Run normal boot with this built NOR image and the package GPIO/USB host')
 p.add_argument('--package-suite',action='store_true',help='Include T46 UART and producer fault controls in the application run')
 p.add_argument('--primary-only',action='store_true',help='Limit the application replay to the production primary clock')
 a=p.parse_args()
 if (a.package_suite or a.primary_only) and not a.application_flash:p.error('Application image required')
 flash=None
 if a.application_flash:
  flash=(ROOT/a.application_flash).resolve();flash.relative_to(ROOT/'build')
  if not flash.is_file():raise ValueError('Missing application flash image')
 chip=(ROOT/a.chip).resolve();out=(ROOT/a.output).resolve();emit=out/'emit'
 for q in (chip,emit,out):q.relative_to(ROOT/'build')
 out.mkdir(parents=True,exist_ok=False)
 prepared=json.loads((chip/'chip-receipt.json').read_text());assert prepared['simulation']
 for n,h in prepared['input_sha256'].items():assert sha(ROOT/n)==h
 for n,h in prepared['artifact_sha256'].items():assert sha(chip/n)==h
 pad=out/'pad_model.v';model_patch=prepare(pad)
 receipt=dict(status='running',commands=[],cases={},scope='Package clock selection and ROM UART recovery, with optional normal-mode application. Physical pad models and behavioral analog and SRAM models.')
 receipt['pad_model_patch']=model_patch
 def run(cmd,label,expected_failure=None):
  start=time.monotonic()
  with (out/(label+'.log')).open('w') as log:r=subprocess.run(list(map(str,cmd)),cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,timeout=600)
  receipt['commands'].append(dict(command=list(map(str,cmd)),seconds=time.monotonic()-start,returncode=r.returncode))
  if expected_failure is None:assert r.returncode==0,label
  else:
   if r.returncode!=1 or expected_failure not in (out/(label+'.log')).read_text().splitlines():
    raise ValueError('Wrong negative-control outcome: '+label)
 rom_dir=ROOT/'build/t36/rom';rom_receipt=json.loads((rom_dir/'result.json').read_text())
 assert rom_receipt['status']=='built' and rom_receipt['negative_control'] is None
 for n,h in rom_receipt['source_sha256'].items():assert sha(pathlib.Path(n))==h,n
 for n,h in rom_receipt['artifact_sha256'].items():assert sha(rom_dir/n)==h,n
 tracked=subprocess.check_output(['git','ls-files','-c','-o','--exclude-standard','-z'],cwd=ROOT,text=True).split('\0')
 sources_before={n:sha(ROOT/n) for n in set(tracked) if n and (n.endswith('.scala') or n in ('build.sbt','tools/sbt.py','tools/env/lock.json'))}
 for directory in ('build/t20/map','build/t20/i1','build/t21/gpio','build/t21/timers','build/t21/aon_timer','build/t23/dma','build/t24/pinmux','build/t26/watchdog','build/t28/boot_control','build/t30/qspi','build/plan05/aon_spi','build/plan05/aon_gpio'):
  for q in (ROOT/directory).rglob('*.json'):sources_before[q.relative_to(ROOT).as_posix()]=sha(q)
 receipt['emission_source_sha256']=sources_before
 descriptor_fault=out/'descriptor-fault'
 fault_arg=' '+descriptor_fault.relative_to(ROOT).as_posix() if a.package_suite else ''
 run([sys.executable,'tools/sbt.py',f'hw/Test/runMain deadhorse.top.EmitPadModel {emit.relative_to(ROOT).as_posix()}{fault_arg}'],'emit')
 wrapper=out/'PadBootTest.sv';wrapper.write_text('''`timescale 1ns/1ps
module PadBootTest(input clk,backup,select_backup,wall_clock,reset_n,model_lfClock,model_porReference,gpio_bias,
 input [11:0] model_supplyMv,inputs,
 input [39:0] external_data,external_enable,output [39:0] observed,
 output [39:0] drive,output selected_clock,output [6:0] status);
 wire clock_pad=clk;wire reset_pad=reset_n;wire [11:0] inputs_pad=inputs;
 tri [39:0] pads;wire [1:0] analog={select_backup,backup};
`ifdef T45_APPLICATION
 // USB full-speed board attach and host pulldowns. External USB drive is strong.
 assign (weak1, weak0) pads = {4'bzzzz, 1'b0, pads[36], {30{1'bz}}, gpio_bias, 1'bz, gpio_bias, 1'bz};
`endif
 assign selected_clock=dut.i_chip_core.soc.selectedSourceClock;
 for(genvar i=0;i<40;i=i+1) begin assign pads[i]=external_enable[i]?external_data[i]:1'bz;end
 assign observed=pads;
 assign drive=dut.bidir_CORE2PAD_OE;
 assign status={dut.i_chip_core.status_coreSleeping,dut.i_chip_core.status_coreReady,
  dut.i_chip_core.status_fault,dut.i_chip_core.status_sourceStable,
  dut.i_chip_core.status_mainLevel,dut.i_chip_core.status_servicesReleased,dut.i_chip_core.status_aonReleased};
 chip_top dut(.clk_PAD(clock_pad),.rst_n_PAD(reset_pad),.input_PAD(inputs_pad),
  .bidir_PAD(pads),.analog_PAD(analog),.model_lfClock(model_lfClock),
  .model_porReference(model_porReference),.model_supplyMv(model_supplyMv));
 always @* begin
  assert(dut.input_CORE2PAD_PU==0 && dut.input_CORE2PAD_PD==0);
  assert(dut.bidir_CORE2PAD_PU==0 && dut.bidir_CORE2PAD_PD==0);
  assert((dut.bidir_CORE2PAD_IE & dut.bidir_CORE2PAD_OE)==0);
 end
 always @(negedge wall_clock) if(!reset_n) begin
  #5; // Settle the foundry model's 1 ns reset-pad propagation first.
  assert(dut.bidir_CORE2PAD_OE==40'h1000000001);
  assert(dut.bidir_CORE2PAD[0] && !dut.bidir_CORE2PAD[36]);
 end
endmodule
''')
 sources=sorted(emit.glob('*.sv'))+sorted(emit.glob('*.v'));package=emit/'dm_pkg.sv';sources.remove(package);sources.insert(0,package)
 sources += [chip/'src/chip_top.sv',chip/'src/chip_core.sv',chip/'src/chip_pad_feedback.sv',pad,wrapper]
 sources += sorted((chip/'ip').glob('*/vh/*.v'))
 sources += [ROOT/'hw/vendor/ibex_ref/vendor/lowrisc_ip/ip/prim_generic/rtl/prim_generic_clock_gating.sv']
 control=out/'warnings.vlt';control.write_text('`verilator_config\n'+f'lint_off -rule CMPCONST -file "{emit}/dm_csrs.sv" -match "Comparison is constant due to limited range*"\n'+f'lint_off -rule SPECIFYIGN -file "{pad}"\n')
 with control.open('a') as f:
  for pin in ('DVDD','DVSS','VDD','VSS'):
   f.write(f'lint_off -rule PINMISSING -file "*/chip_top.sv" -match "Instance has missing pin: \'{pin}\'"\n')
 inputs=[*sources,control,HERE/'pad_boot.cpp',HERE/'pad_model.py',pathlib.Path(__file__),ROOT/'dv/soc/boot/nor.hpp',ROOT/'dv/soc/boot/wire_protocol.py',chip/'chip-receipt.json',ROOT/'tools/env/lock.json',rom_dir/'rom.hex',rom_dir/'result.json']
 if flash:
  headers=sorted(HERE.glob('pad_e2e*.hpp'))
  if HERE/'pad_e2e.hpp' not in headers:raise ValueError('Missing package application host')
  inputs.extend([flash,*headers])
 receipt['input_sha256']={str(q.relative_to(ROOT)):sha(q) for q in inputs}
 try:
  cflags='-I'+str(ROOT/'dv/soc/boot')
  if flash:cflags+=' -DT45_PAD_APPLICATION -I'+str(HERE)
  def compile_model(directory,file_list):
   run(['verilator','--cc','--exe','--build','--assert','--timing','--timescale','1ns/1ps','-Dfunctional',
    *(['-DT45_APPLICATION'] if flash else []),'-DENABLE_INITIAL_MEM_','-DENABLE_INITIAL_REG_',
    '-I'+str(chip/'src'),'-j','4','--top-module','PadBootTest','-CFLAGS',cflags,'--Mdir',out/directory,
    control,*file_list,HERE/'pad_boot.cpp'],'compile-'+directory)
  compile_model('obj',sources)
  host=out/'request.bin';host.write_bytes(request(5,1))
  expected=[dict(op=5,seq=1,address=0,payload=b'\0\1'+(0x35304844).to_bytes(4,'little')+(0x117).to_bytes(4,'little'))]
  def execute(case):
   hf,aon,bypass,other,scenario=case
   label=f'{scenario}-hf{hf}-aon{aon}-bypass{bypass}-{other}'
   response=out/(label+'.reply')
   run([out/'obj/VPadBootTest',host,response,aon,bypass,hf,other,scenario,*([flash] if scenario=='application' else [])],label)
   if scenario=='recovery':
    frames=[pathlib.Path(str(response)+str(epoch)).read_bytes() for epoch in (0,1)]
    for frame in frames:assert replies(frame)==expected
    receipt['cases'][label]=dict(request_hex=host.read_bytes().hex(),observed_frames=[f.hex() for f in frames],
      expected=dict(op=5,seq=1,address=0,payload_hex=expected[0]['payload'].hex()))
   elif scenario=='application':
    receipt['cases'][label]=[line for line in (out/(label+'.log')).read_text().splitlines() if line.startswith('WIRE ')]
   else:receipt['cases'][label]=(out/(label+'.log')).read_text().splitlines()[-1]
  if flash:
   cases=[(hf,hf,hf,'low','application') for hf in ((0,) if a.primary_only else (0,1))]
   if a.package_suite:cases.extend((0,aon,aon,'low','recovery') for aon in (0,1))
  else:
   cases=[(hf,(index+hf)%2,(index+hf)%2,other,'recovery') for hf in (0,1)
          for index,other in enumerate(('low','high','toggle'))]
   cases.extend((hf,hf,hf,'toggle',missing) for hf in (0,1) for missing in ('missing-low','missing-high'))
  def test_fault(kind,original,replacement,message):
   directory='obj-'+kind
   compile_model(directory,[replacement if f==original else f for f in sources])
   run([out/directory/'VPadBootTest',host,out/(kind+'.reply'),0,0,0,'low','application',flash],
       kind,expected_failure=message)
   lines=(out/(kind+'.log')).read_text().splitlines()
   receipt['cases'][kind]=dict(required_failure=message,wire=[s for s in lines if s.startswith('WIRE ')],
     original_sha256=sha(original),mutant_sha256=sha(replacement))
   if kind=='descriptor-fault':
    # One VID byte differs; all three packets reached the independent CRC checker.
    if 'WIRE epoch=0 descriptor=120100020200000801000000100100000001 crc16=valid' not in lines:
     raise ValueError('Descriptor control did not produce the isolated on-wire corruption')
  with ThreadPoolExecutor(max_workers=4) as workers:
   jobs=[workers.submit(execute,case) for case in cases]
   if a.package_suite:
    socket=chip/'src/chip_core.sv'
    mutant=out/'gpio-fault'/socket.name;mutant.parent.mkdir()
    original='.pins_inactive_gpioIn(sampled[3:1])'
    wrong='.pins_inactive_gpioIn({sampled[3:2], sampled[2]})'
    content=socket.read_text()
    if content.count(original)!=1:raise ValueError('Ambiguous GPIO adapter mutation')
    mutant.write_text(content.replace(original,wrong))
    jobs.append(workers.submit(test_fault,'gpio-fault',socket,mutant,'GPIO0 to GPIO2 pad echo mismatch'))
    jobs.append(workers.submit(test_fault,'descriptor-fault',emit/'UsbControl.sv',descriptor_fault/'UsbControl.sv','USB device descriptor mismatch'))
   for job in jobs:job.result()
  if not flash:
   # Swap the actual PAD terminals on the authenticated receiver instances.
   top=chip/'src/chip_top.sv'; mutant=out/'fault'/top.name;mutant.parent.mkdir()
   text=top.read_text()
   for before,after in [('clk_PAD','T45_SWAP_PRIMARY'),('analog_PAD[0]','clk_PAD'),('T45_SWAP_PRIMARY','analog_PAD[0]')]:
    text,count=re.subn(r'(\.PAD\s*\(\s*)'+re.escape(before)+r'(\s*\))',lambda m:m[1]+after+m[2],text)
    if count!=1:raise ValueError('Ambiguous package terminal in fault fixture: '+before)
   mutant.write_text(text)
   compile_model('obj-swapped',[mutant if f==top else f for f in sources])
   run([out/'obj-swapped/VPadBootTest',host,out/'swapped.reply',1,1,1,'toggle','missing-low'],
       'swapped-pad-fault',expected_failure='Unselected clock reached selected root')
   receipt['cases']['swapped-pad-fault']='Swapped primary and backup receiver PAD terminals rejected'
  assert all(sha(ROOT/n)==h for n,h in receipt['input_sha256'].items())
  assert all(sha(ROOT/n)==h for n,h in sources_before.items())
  receipt['status']='pass'
 except Exception as e:
  receipt.update(status='failed',error=str(e));raise
 finally:
  receipt['artifact_sha256']={str(q.relative_to(out)):sha(q) for q in out.rglob('*') if q.is_file() and q.name!='result.json'}
  (out/'result.json').write_text(json.dumps(receipt,indent=2)+'\n')
 print('PASS package verification:',len(receipt['cases']),'cases')
if __name__=='__main__':main()
