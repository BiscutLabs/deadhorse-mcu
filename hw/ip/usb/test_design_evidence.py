"""The nonblocking audit still reports independent stale and missing artifacts."""
import json
from pathlib import Path
import tempfile
import unittest

from provenance import Audit, ROOT, report


class DesignEvidenceTests(unittest.TestCase):
    def test_receipt_relative_checkpoint_and_missing_sibling(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'build') as temp:
            base = Path(temp)
            receipt = base/'result.json'
            changed = base/'netlist.json'
            changed.write_bytes(b'changed')
            receipt.write_text(json.dumps({'checkpoint_sha256': {
                'netlist.json': '1'*64, 'gone.ys': '2'*64}}))
            audit = Audit()
            audit.document(receipt)
            self.assertEqual({row['id']:row['status'] for row in audit.rows},
                             {f'{receipt}:{changed}':'stale',f'{receipt}:{base/"gone.ys"}':'missing'})

    def test_all_siblings_and_nested_archive_hashes_reported(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'build') as temp:
            base = Path(temp)
            receipt = base/'result.json'
            wrong, missing, changed = (base/name for name in ('wrong.v','missing.log','changed.sv'))
            wrong.write_bytes(b'wrong')
            changed.write_bytes(b'changed')
            receipt.write_text(json.dumps({
                'sources':{str(wrong):'1'*64},
                'files':{str(missing):{'sha256':'2'*64}},
                'log':{'path':str(changed),'sha256':'3'*64}}))
            audit = Audit()
            audit.document(receipt)
            self.assertEqual({row['id']:row['status'] for row in audit.rows},
                             {f'{receipt}:{wrong}':'stale',f'{receipt}:{missing}':'missing',
                              f'{receipt}:{changed}':'stale'})

    def test_absent_manifest_keeps_all_three_groups_visible(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'build') as temp:
            rows = report(None, Path(temp), Path(temp))['bindings']
            self.assertEqual({r['id']:r['status'] for r in rows},
                             dict(packet='missing', sampling='missing', physical='missing'))
