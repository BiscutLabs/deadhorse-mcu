"""Offline negative controls for physical reversal, delay and settling evidence."""
import unittest

from incident_audit import Flight, Input, Pins, Pose, Read, REVERSE_PHASES, score_incident, score_reversals, source_delay


def fixture(fault=None):
    durations=(1,1.2,4,4,3,4,5,3,4,5,3,4,5,1,.02)
    t=radio_seq=0
    x=y=0.
    z=.1
    reads,poses,rc,pwm=[],{},[],[]
    for phase,duration in zip(REVERSE_PHASES,durations,strict=True):
        for _ in range(round(duration*500)):
            hx,hy,hz=0,0,0
            armed=phase not in ("pad","disarm-final","shutdown")
            c=[992,992,172,992,1811 if armed else 172,992 if phase=="shutdown" else 1811,992]
            if phase=="climb":
                c[6]=1524
                hz=.6
            if phase.startswith("full"):
                ch=1 if phase in ("full-forward","full-back") else 0
                sign=-1 if phase in ("full-back","full-left","full-left-again") else 1
                c[ch]=1811 if sign>0 else 172
                if fault=="partial_stick": c[ch]=992
                if ch==1: hx=.8*sign
                else: hy=-.8*sign
                if fault=="no_reversal" and phase=="full-left": hy=-.8
                if fault=="diagonal" and phase=="full-left": hx=.4
            if fault=="neutral_drift" and phase=="neutral-left": hy=.3
            x+=hx*.002
            y+=hy*.002
            z+=hz*.002
            seq=t//2000+1
            reads.append(Read(t,seq,97))
            poses[seq]=Pose(seq*2_000_000,[x,y,z],[hx,hy,hz],0.,35 if fault=="tilt" and phase=="full-back" else 4,
                            seq,0,0,0,0)
            if t%20000==0:
                radio_seq+=1
                rc.append(Input(t,radio_seq,c,dict(phase=phase)))
            if t%4000==0:
                enabled=armed and not (fault=="cutoff" and phase=="full-right")
                pwm.append(Pins(t,seq,511 if enabled else 0,511 if enabled else 0,3950 if enabled else 0))
            t+=2000
    return Flight((rc,pwm,reads,poses,[]))


class IncidentAuditTests(unittest.TestCase):
    def test_input_replay_cannot_pass_dropped_outputs_or_modified_pilot_commands(self):
        original,new=[],[]
        origin=0xffff0000
        for seq in range(1,2401):
            c=[1811 if 1773<=seq<=1851 else 992,992,172,992,1811,1811,
               1811 if 2122<=seq<=2156 else 172 if 2162<=seq<=2330 else 992]
            n=seq if seq<2400 else 0xfffffffe
            t=20000*(seq-1)
            original.append(Input(t,n,c,None))
            new.append(Input(t,seq,c,dict(incident_origin_us=origin,incident_seq=n,incident_elapsed_us=t,
                                          incident_start_us=(origin+t)&0xffffffff)))
        new.append(Input(t+20000,2401,[992]*7,dict(phase="shutdown")))
        class Example:
            radio=new
            pins=[Pins(t+4000,1,0,0,0)]
            cut=False
            def window(self,start,end):
                v=.5 if start==new[2121].at else -.5 if start>new[2161].at else 0
                return [Pose(0,[0,0,2],[0,0,v],0,4,0,0,0,0,0)]*2
            def active(self,start,end):
                return not (self.cut and start<=36_440_000<end)
        f=Example()
        checks,_=score_incident(f,original,origin)
        self.assertTrue(all(checks.values()),checks)
        f.cut=True
        checks,_=score_incident(f,original,origin)
        self.assertFalse(checks["active_through_incident"])
        f.radio=list(new)
        f.radio[1819]=new[1819]._replace(channels=[992]*7)
        with self.assertRaisesRegex(ValueError,"differs from original"):
            score_incident(f,original,origin)

    def test_genuine_opposite_directions_and_recovery(self):
        checks,_=score_reversals(fixture())
        self.assertTrue(all(checks.values()),checks)
        for fault,key in (("no_reversal","full-left_response"),("diagonal","full-left_response"),
                          ("neutral_drift","neutral-left_stops"),
                          ("tilt","reversal_attitude_and_height"),("cutoff","all_nine_active")):
            with self.subTest(fault=fault):
                checks,_=score_reversals(fixture(fault))
                self.assertFalse(checks[key])
        with self.assertRaisesRegex(ValueError,"incorrect full-scale"):
            score_reversals(fixture("partial_stick"))

    def test_original_signed_slip_and_physical_release(self):
        old,new={},{}
        for seq in range(1,18204):
            deadline=seq*2_000_000
            slip=43_000_000 if seq==18202 else 0
            old[seq]=Pose(0,None,None,0,0,0,175_000_000+deadline+slip,0,0,deadline)
            due=1_000_000_000+deadline
            available=due-32_000_000+slip
            new[seq]=Pose(0,None,None,0,0,0,max(due,available),0,0,deadline,due,available)
        meta=dict(incident_sensor_delay_samples=len(old),sensor_playout_ns=32_000_000)
        self.assertEqual(source_delay(new,old,meta)["source_slip_at_interrupted_read_ms"],43)
        exact=new[18202]
        for bad in (exact._replace(available=exact.due),exact._replace(host=exact.available-1)):
            new[18202]=bad
            with self.assertRaisesRegex(ValueError,"premature"):
                source_delay(new,old,meta)


if __name__=="__main__":
    unittest.main()
