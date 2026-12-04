"""Check FPGA factory-image geometry, boot-header checksums and boundary rejections."""
import binascii
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


class PackageTest(unittest.TestCase):
    def setUp(self):
        (ROOT/"build").mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=ROOT/"build")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.app = self.folder/"input.bin"
        self.out = self.folder/"app.flash"

    def pack(self,data,*options):
        self.app.write_bytes(data)
        return subprocess.run([sys.executable,"-B",HERE/"package_app.py","--bin",self.app,
                               "--output",self.out,*options],capture_output=True,text=True)

    def test_exact_slot_extent_and_entry(self):
        payload = b"\x01\x00"*10110  # 20220 bytes, all valid c.nop boundaries
        self.pack(payload,"--entry-offset","20218").check_returncode()
        image = self.out.read_bytes()
        self.assertEqual(len(image),65536)
        d = struct.unpack_from("<8I",image)
        self.assertEqual(d[:7],(0x32425352,2,20480,65536,24576,45056,4096))
        self.assertEqual(d[7],binascii.crc32(image[:28]))
        a = d[4]
        h = struct.unpack_from("<24I",image,a)
        self.assertEqual((h[2],h[3],h[4],h[5],h[7],h[12],h[18]),(1,0,20220,20218,4,30720,20480))
        self.assertEqual(h[6],binascii.crc32(payload))
        self.assertEqual(h[22],binascii.crc32(image[a:a+88]))
        self.assertEqual(h[23],0x54494d43)
        self.assertEqual(image[a+256:a+256+len(payload)],payload)
        self.assertEqual(image[a+20480-4:a+20480],bytes.fromhex("73005010"))
        self.assertEqual(image[d[5]:],b"\xff"*(65536-d[5]))

    def test_lite_configuration_and_isa(self):
        lite, config = self.folder/"lite.bin",self.folder/"config.bin"
        lite.write_bytes(bytes.fromhex("13000000"))
        config.write_bytes(b"CFG1")
        self.pack(b"\x01\x00","--lite",lite,"--start-lite","--config",config,"--require-f",
                  "--allocation","512","--generation","0xfffffffe").check_returncode()
        image = self.out.read_bytes()
        h = struct.unpack_from("<24I",image,24576)
        self.assertEqual((h[2],h[3],h[4],h[10],h[12],h[15],h[18]),
                         (0xfffffffe,1,4,4,512,0x40001124,268))
        self.assertEqual(image[24832:24844],b"\x01\x00\x00\x00"+lite.read_bytes()+b"CFG1")

    def test_production_geometry(self):
        payload = b"\x01\x00" * (14336 // 2)
        self.pack(payload, "--main-sram-kib", "16").check_returncode()
        image = self.out.read_bytes()
        a = struct.unpack_from("<8I", image)[4]
        header = struct.unpack_from("<24I", image, a)
        self.assertEqual((header[4], header[12], header[6]), (14336, 14336, binascii.crc32(payload)))
        self.out.unlink()
        self.assertNotEqual(self.pack(payload + b"\x01\x00", "--main-sram-kib", "16").returncode, 0)
        self.assertFalse(self.out.exists())

    def test_golden_fits_whole_app_and_only_erased_upper_half(self):
        payload = b"\x01\x00"+bytes((i*53+(i>>8))%256 for i in range(30718))
        self.pack(payload).check_returncode()
        physical = self.out.read_bytes()
        self.assertEqual(len(physical),65536)
        d = struct.unpack_from("<8I",physical)
        self.assertEqual(d[:7],(0x32425352,2,32768,131072,36864,69632,4096))
        self.assertEqual(d[7],binascii.crc32(physical[:28]))
        h = struct.unpack_from("<24I",physical,d[6])
        self.assertEqual((h[2],h[4],h[6],h[12],h[18]),(0,30720,binascii.crc32(payload),30720,30980))
        self.assertEqual(physical[4352:4352+30720],payload)
        self.out.unlink()
        self.pack(payload,"--layout","golden","--generation","0","--full-image").check_returncode()
        self.assertEqual(self.out.read_bytes(),physical+b"\xff"*65536)

    def test_bad_inputs_never_create_an_image(self):
        for data,args in [
            (b"\x01\x00"*10111,("--layout","slot-a")),(b"\x01\x00",("--entry-offset","1")),
            (b"\x01\x00"*15361,()),(b"\x01\x00",("--layout","golden","--generation","1")),
            (b"\x01\x00",("--entry-offset","2")),(b"\x01\x00\x01",("--entry-offset","2")),
            (b"\x13\x00",()),(b"\x7fELFabcdefgh",()),(b"",()),
            (b"\x01\x00",("--allocation","3")),(b"\x01\x00",("--allocation","30721")),
            (b"\x01\x00",("--generation","0")),(b"\x01\x00",("--generation","0xffffffff")),
            (b"\x01\x00",("--start-lite",))
        ]:
            with self.subTest(args=args,bytes=len(data)):
                self.assertNotEqual(self.pack(data,*args).returncode,0)
                self.assertFalse(self.out.exists())


if __name__=="__main__":
    unittest.main()
