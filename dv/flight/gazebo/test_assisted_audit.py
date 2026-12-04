"""Independent assisted-mode oracle controls. All inputs are synthesized offline."""
import math
import unittest

from assisted_audit import PHASES, pin_evidence, score
from receiver import channel_frame
from realtime_audit import GNSS_EMPTY, GNSS_FIELDS, receiver_gnss
from test_xbox_audit import GROUND, IDENT, timed
from xbox_audit import WINMM, XINPUT, XboxReports


def capture(mutation=None):
    phases=list(PHASES)
    phases.insert(phases.index("reconnect"),"loss")
    durations=(1,1.2,4,8,3,5,3,5,3,5,3,5,3,5,3,5,2,5,3,1,2,.5,1,.5,.02)
    n=radio=0
    x=y=heading=0.
    z=.1
    prev=None
    # Absolute independent receiver codes for centered switches and scripted sticks.
    moves={"forward":(1,1402),"back":(1,582),"right":(0,1402),"left":(0,582),
           "forward-rotated":(1,1402),"yaw":(3,500),"descend":(6,582),"climb":(6,1524),"relaunch":(6,1483)}
    for name,seconds in zip(phases,durations,strict=True):
        for j in range(round(seconds*500)):
            t=n*2_000_000
            dx=dy=dz=0.
            if name in ("forward","back","right","left","forward-rotated"):
                # Deliberately use a signed axis angle instead of the audit's basis-vector formula.
                bearing=heading+{"forward":0,"back":math.pi,"right":-math.pi/2,"left":math.pi/2,
                                 "forward-rotated":0}[name]
                if mutation=="world_forward" and name=="forward-rotated": bearing=0
                dx,dy=.5*math.cos(bearing),.5*math.sin(bearing)
            if name=="yaw":
                heading-=math.pi/3/1500
            if mutation=="creep" and name=="brake-forward":
                dx=.3
            if name in ("climb","relaunch"): dz=.65
            if name=="descend": dz=-.5
            x+=dx*.002
            y+=dy*.002
            z+=dz*.002
            if n%50==0:
                fix=t
                values=(x+(.1 if mutation=="gnss_bias" else 0),y,dx,dy)
            if n%10==0:
                baro=t
                pa=101325*math.exp(-z/8434.5)
            state=dict(position=[x,y,z],linear_velocity=[dx,dy,dz],sim_ns=t,pressure_sim_ns=baro,pressure_pa=pa,
                       gnss_sim_ns=fix,quaternion_wxyz=[math.cos(heading/2),0,0,math.sin(heading/2)],
                       **dict(zip(GNSS_FIELDS,values)))
            yield dict(kind="plant",input_seq=n+1,state=state)
            yield dict(kind="spi",seq=n+1,start_us=t//1000)
            if n%10==0 and name!="loss":
                radio+=1
                c=[992,992,172,992,172 if name in ("pad","disarm","disarm-final","shutdown") else 1811,
                   992 if name=="shutdown" else 1811,992,0x5a5,0,792,1,1024,1024,1024,1024,1]
                if name in moves:
                    i,value=moves[name]
                    c[i]=value
                yield dict(kind="pilot",seq=radio,phase=name)
                yield dict(kind="rc",seq=radio,start_us=t//1000,frame=channel_frame(c).hex())
                prev=t//1000
            if n%2==0:
                enabled=(name not in ("pad","disarm","reconnect","disarm-final","shutdown") and
                         not (name=="arm" and j==0) and
                         (name!="loss" or t//1000-prev<104000))
                motor=1000 if name=="arm" or mutation=="no_thrust" and name=="hover" else 1320
                yield dict(kind="pwm",rise_us=t//1000,oe_mask=511 if enabled else 0,
                           valid_mask=511 if enabled else 0,width_us=[motor]*3+[1500]*6 if enabled else [0]*9)
            n+=1


class AssistedAuditTest(unittest.TestCase):
    def test_prior_rise_report_at_rearm_requires_invalid_widths_and_correct_epoch(self):
        phase=dict(pad=0,arm=8000,climb=24000,hover=28000,disarm=80000,
                   **{"rearm-pad":128000,"disarm-final":312000}, relaunch=144000,reconnect=292000,shutdown=328000)
        pwm=[]
        for t in range(0,336000,4000):
            oe=511 if 12000<=t<80000 or 132000<=t<260000 else 0
            if t==132000:
                pwm.append((78000,511,0,0))
            width=(3000 if 12000<=t<24000 else 4050) if oe else 0
            pwm.append((t,oe,oe,width))
        checks,m=pin_evidence(pwm,phase,156000)
        self.assertTrue(all(checks.values()),checks)
        self.assertEqual(m["incomplete_prior_epoch_reports_at_rearm"],1)
        for corrupt in ((78000,511,511,4050),(42000,511,0,0)):
            changed=[corrupt if p==(78000,511,0,0) else p for p in pwm]
            with self.assertRaisesRegex(ValueError,"timestamp regression"):
                pin_evidence(changed,phase,156000)

    def test_pose_pin_and_sensor_controls(self):
        checks,metrics=score(capture(),0)
        self.assertTrue(all(checks.values()),checks)
        self.assertAlmostEqual(metrics["right_yaw_deg"],-60,delta=.1)
        for cause,key in (("world_forward","forward-rotated_body_translation"),("creep","brake-forward_holds_position"),
                          ("no_thrust","all_nine_active_nonidle"),("gnss_bias","gnss_matches_truth")):
            with self.subTest(cause=cause):
                checks,_=score(capture(cause),0)
                self.assertFalse(checks[key],checks)

    def test_gnss_roundtrip_source_invalid_and_sequence(self):
        prev=(None,GNSS_EMPTY,2047)
        def obs(t,now,e,expect,stamp):
            return receiver_gnss(dict(sim_ns=now,gnss_sim_ns=t,**dict(zip(GNSS_FIELDS,(e,-.08,.01,-.02)))),
                                 prev,dict(gnss_sim_ns=stamp,gnss_word=expect))[0]
        word=[1025,1022,1025,1022,1]
        prev=obs(100,100,.04,word,100)
        self.assertEqual(obs(200,150_000_200,4,word,100),prev)
        prev=obs(300,300,40.92,list(GNSS_EMPTY),300)  # 2047 is reserved
        self.assertEqual(obs(400,400,.04,word[:-1]+[2],400)[2],2)
        with self.assertRaisesRegex(ValueError,"GNSS differs"):
            obs(400,400,.04,word[:-1]+[3],400)

    def test_xinput_to_physical_uart_and_fallback_loss(self):
        ident=dict(IDENT,axes=5,buttons=16,type=1,subtype=1,winmm_slot=0,xinput_slot=0,
                   raw_path=r"\\?\HID#test&VID_045E&PID_02E0&IG_00#device")
        oracle=XboxReports("xbox-assisted")
        previous=None
        radio=0
        cases=((0,0,0,0,0,0,32767,False),                 # Right Y is intentionally ignored.
               (0x1000,100,0,0,0,0,0,False),               # A + LT is ineligible.
               (0,0,0,0,0,0,0,False),
               (0x1000,0,0,0,0,0,0,True),
               (0,50,200,32767,-32768,32767,-32768,True), # RT-LT and right-stick X
               (0x3000,0,0,0,0,0,0,False))                # Both A and B: B wins.
        for i,(buttons,lt,rt,lx,ly,rx,ry,armed) in enumerate(cases):
            c=[1811 if lx else 992,172 if ly else 992,172,172 if rx else 992,1811 if armed else 172,
               1811,992+round(((rt if rt>10 else 0)-(lt if lt>10 else 0))*(819 if rt>=lt else 820)/255)]+[992]*9
            stamp=1_000_000_000+i*20_000_000
            phase="armed" if armed else "disarmed"
            reading=dict(raw=[i,buttons,lt,rt,lx,ly,rx,ry],valid=True,channels=c,profile=XINPUT,host_ns=stamp,
                         flight_s=i*.02,source="xbox-input",phase=phase,identity=ident)
            previous=timed(reading,i+1,previous)
            radio+=1
            oracle.poll(dict(reading=previous,host_ns=stamp-1,poll_end_ns=stamp,flight_s=i*.02,next_radio_seq=radio))
            p=[0x5a5,0,792,1]
            g=[1024]*4+[1]
            actual=c[:7]+p+g
            if i==4:
                corrupt=actual.copy()
                corrupt[6]=992
                with self.assertRaisesRegex(ValueError,"radio frame"):
                    oracle.sent(radio,corrupt,phase,stamp+1,pressure=p,gnss=g)
            oracle.sent(radio,actual,phase,stamp+1,pressure=p,gnss=g)
        # A physically identified WinMM device is still ineligible for assisted inputs.
        stamp+=20_000_000
        reading=dict(reading,raw=GROUND,valid=False,channels=None,identity=IDENT,profile=WINMM,host_ns=stamp,
                     phase="controller-lost")
        oracle.poll(dict(reading=timed(reading,7,previous),host_ns=stamp-1,poll_end_ns=stamp,
                         flight_s=reading["flight_s"],next_radio_seq=None))


if __name__=="__main__":
    unittest.main()
