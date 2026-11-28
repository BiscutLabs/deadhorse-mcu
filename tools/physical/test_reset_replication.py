import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from tools.physical.reset_replication import CELL, replicate, verify


def fixture(count=150):
    m = dict(ports={'clock': dict(direction='input', bits=[2]),
                    'reset_n': dict(direction='input', bits=[3])}, netnames={}, cells={})
    for name, q, d in [('parent', 4, '1'), ('leaf', 5, 4)]:
        m['cells'][name] = dict(type=CELL, parameters={}, attributes={},
            port_directions={'D':'input','Q':'output','CLK':'input','RN':'input'},
            connections={'D':[d],'Q':[q],'CLK':[2],'RN':[3]})
    for i in range(count):
        m['cells']['sink'+str(i)] = dict(type=CELL, parameters={}, attributes={},
            port_directions={'D':'input','Q':'output','CLK':'input','RN':'input'},
            connections={'D':['0'],'Q':[i+6],'CLK':[2],'RN':[5]})
    return m


class ResetReplicationTest(unittest.TestCase):
    def test_yosys_namespace_roundtrip(self):
        new,_=replicate(fixture(),['parent','leaf'])
        base=Path(__file__).resolve().parents[2]/'build'
        with tempfile.TemporaryDirectory(prefix='reset-replication-',dir=base) as directory:
            path=Path(directory)/'module.json'
            path.write_text(json.dumps({'modules':{'fixture':new}}))
            command=['yosys','-Q','-T','-p',f'read_json {path}; write_json {directory}/export.json']
            r=subprocess.run(command,capture_output=True,text=True,timeout=30)
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            # RTLIL shares a namespace between cells and wires.
            name=next(n for n in new['cells'] if n.startswith('reset_leaf_copy_'))
            new['netnames'][name]=new['netnames'].pop(name+'_q')
            path.write_text(json.dumps({'modules':{'fixture':new}}))
            r=subprocess.run(command,capture_output=True,text=True,timeout=30)
            self.assertNotEqual(r.returncode,0)
            self.assertIn('count_id',r.stdout+r.stderr)

    def test_exact_bounded_partition(self):
        for count in (1, 64, 65, 150, 5000):
            old=fixture(count);new,rows=replicate(old,['parent','leaf'])
            self.assertEqual(verify(old,new,['parent','leaf'],rows)['status'],'pass')
            self.assertEqual(old,fixture(count))

    def test_actual_faults(self):
        old=fixture();new,rows=replicate(old,['parent','leaf']);name=rows[0]['name']
        for pin,value in [('CLK',[3]),('RN',[4]),('D',['0'])]:
            bad=copy.deepcopy(new);bad['cells'][name]['connections'][pin]=value
            with self.assertRaisesRegex(ValueError,'Changed copy'):
                verify(old,bad,['parent','leaf'],rows)
        bad=copy.deepcopy(new);bad['cells']['sink0']['connections']['RN']=[4]
        with self.assertRaisesRegex(ValueError,'Original graph'):
            verify(old,bad,['parent','leaf'],rows)
        bad=copy.deepcopy(new);bad['cells'][rows[0]['targets'][0][0]]['connections']['RN']=[5]
        with self.assertRaisesRegex(ValueError,'load partition'):
            verify(old,bad,['parent','leaf'],rows)
        bad=copy.deepcopy(new);badrows=copy.deepcopy(rows)
        bad['cells'][name]['connections']['Q']=[5];badrows[0]['q']=5
        with self.assertRaisesRegex(ValueError,'Multiple candidate drivers'):
            verify(old,bad,['parent','leaf'],badrows)
        for change in ('empty','duplicate','metadata','external'):
            bad=copy.deepcopy(new);badrows=copy.deepcopy(rows);base=copy.deepcopy(old)
            if change=='empty':badrows[0]['targets']=[]
            if change=='duplicate':badrows[0]['targets']*=2
            if change=='metadata':bad['cells'][name]['attributes'].pop('reset_copy_of')
            if change=='external':base['ports']['out']=dict(direction='output',bits=[5])
            with self.assertRaises(ValueError):verify(base,bad,['parent','leaf'],badrows)
        with self.assertRaisesRegex(ValueError,'32..64'):
            verify(old,new,['parent','leaf'],rows,128)

    def test_reject_arbitrary_state_and_duplicate(self):
        old=fixture()
        for names in ([],['leaf','leaf'],['sink0']):
            with self.assertRaises(ValueError):replicate(old,names)
        old['cells']['parent']['connections']['RN']=[5]
        with self.assertRaisesRegex(ValueError,'cycle'):replicate(old,['parent','leaf'])


if __name__=='__main__':unittest.main()
