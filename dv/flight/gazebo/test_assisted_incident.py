import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

from assisted_incident import IncidentRadio
from realtime_audit import rc_channels
from receiver import channel_frame
from stream_link import RAW_HEADER
import stream_wire


class IncidentTests(unittest.TestCase):
    def capture(self, folder, corrupt_echo=False):
        controls=[992,990,172,992,172,1811,992]
        # Source sensor fields deliberately represent unrelated previous-flight readings.
        stored=channel_frame([*controls,0x5a5,2,99,133,5,6,7,8,999])
        moved=channel_frame([1811,*controls[1:4],1811,*controls[5:],0x5a5,2,99,133,5,6,7,8,1000])
        rows=[dict(kind="pilot",seq=i+1,frame=frame.hex(),phase=phase) for i,(frame,phase)
              in enumerate(((stored,"disarmed"),(moved,"armed")))]
        trace, wire = folder/"events.jsonl",folder/"uart.wire"
        trace.write_text("".join(json.dumps(r)+"\n" for r in rows))
        with wire.open("wb") as file:
            for i,frame in enumerate((stored,stored if corrupt_echo else moved)):
                # Original board timer wraps; the replay still needs a positive 20013 us separation.
                payload=struct.pack("<I",(0xfffffff0+20013*i)&0xffffffff)+frame
                packet=stream_wire.encode(0x84,77,i+1,payload)
                file.write(RAW_HEADER.pack(b"R",i+1,len(packet))+packet)
        metadata={"source":"xbox-assisted","session":77}
        metadata.update({p.name+"_sha256":hashlib.sha256(p.read_bytes()).hexdigest() for p in (trace,wire)})
        (folder/"result.json").write_text(json.dumps(metadata))

    def test_original_commands_fresh_sensors_and_wrap(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            self.capture(folder)
            replay=IncidentRadio.from_capture(folder)
            state=dict(sim_ns=100_000_000,pressure_sim_ns=100_000_000,pressure_pa=101325.,
                       gnss_sim_ns=100_000_000,gnss_east_m=1.,gnss_north_m=-2.,gnss_east_m_s=.5,gnss_north_m_s=-.5)
            _,first=replay.sample_pilot(0,state)
            channels=rc_channels(first.frame())
            self.assertEqual(channels[-5:],[1049,974,1074,974,1])
            self.assertEqual(channels[8]+2048*channels[9],1621200)
            self.assertIsNone(replay.sample_pilot(.02,state)[1])
            phase,second=replay.sample_pilot(.022,state)
            self.assertEqual(phase,"incident-armed")
            self.assertEqual(rc_channels(second.frame())[:7],[1811,990,172,992,1811,1811,992])
            self.assertEqual(replay.diagnostics["incident_elapsed_us"],20013)
            self.assertIsNone(replay.sample_pilot(.5,state)[1])

    def test_rejects_different_echo_and_tampered_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            self.capture(folder,corrupt_echo=True)
            with self.assertRaisesRegex(ValueError,"differs from captured UART"):
                IncidentRadio.from_capture(folder)
            with (folder/"uart.wire").open("ab") as file:
                file.write(b"!")
            with self.assertRaisesRegex(ValueError,"source digest differs"):
                IncidentRadio.from_capture(folder)
