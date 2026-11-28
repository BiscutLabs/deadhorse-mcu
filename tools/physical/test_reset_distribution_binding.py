import copy
import unittest

from tools.physical.reset_distribution_binding import source_stages


def fixture():
    m=dict(ports={'clk':dict(direction='input',bits=[2]),
                  'parent_n':dict(direction='input',bits=[3]),
                  'released':dict(direction='output',bits=[5])},
           netnames={'release_stage_0':dict(bits=[4]),'release_stage_1':dict(bits=[5])},cells={})
    m['cells']['invert']=dict(type='$not',parameters={'A_WIDTH':'1','Y_WIDTH':'1','A_SIGNED':'0'},
        port_directions={'A':'input','Y':'output'},connections={'A':[3],'Y':[6]})
    for name,q,d in [('first',4,'1'),('last',5,4)]:
        m['cells'][name]=dict(type='$aldff',parameters={'WIDTH':'1','CLK_POLARITY':'1','ALOAD_POLARITY':'1'},
            port_directions={'D':'input','CLK':'input','ALOAD':'input','AD':'input','Q':'output'},
            connections={'D':[d],'CLK':[2],'ALOAD':[6],'AD':['0'],'Q':[q]})
    return m


class ResetDistributionBindingTest(unittest.TestCase):
    def test_exact_pipeline(self):
        self.assertEqual(source_stages(fixture()),['first','last'])

    def test_actual_topology_faults(self):
        for pin,value in [('D',['1']),('CLK',[7]),('ALOAD',[4]),('AD',['1'])]:
            m=fixture();m['cells']['last']['connections'][pin]=value
            with self.assertRaises(ValueError):source_stages(m)
        for parameter in ('WIDTH','CLK_POLARITY','ALOAD_POLARITY'):
            m=fixture();m['cells']['first']['parameters'][parameter]='0'
            with self.assertRaises(ValueError):source_stages(m)
        m=fixture();m['ports']['released']['bits']=[4]
        with self.assertRaises(ValueError):source_stages(m)
        m=fixture();m['cells']['duplicate']=copy.deepcopy(m['cells']['last'])
        with self.assertRaises(ValueError):source_stages(m)
        m=fixture();m['netnames']['release_stage_1']['bits']=[4]
        with self.assertRaises(ValueError):source_stages(m)


if __name__=='__main__':unittest.main()
