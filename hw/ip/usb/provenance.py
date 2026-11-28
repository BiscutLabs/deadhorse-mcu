"""Read-only audit of packet, sampling and physical receipts for a fast-tier emission."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from evidence import ROOT, collect, local, sampling_evidence
from physical_evidence import collect as physical_evidence


class Audit:
    def __init__(self):
        self.rows = []
        self.documents = set()
        self.digests = {}
        self.checked = set()

    def hashes(self, document, value):
        """Check path/digest pairs individually, including siblings after a mismatch."""
        if isinstance(value, list):
            for child in value:
                self.hashes(document, child)
            return
        if not isinstance(value, dict):
            return
        # These maps are written with paths relative to the issuing receipt
        # (or its explicitly named parent). A bare basename is still a
        # binding when the artifact has disappeared.
        for field in ('artifact_sha256', 'checkpoint_sha256', 'parent_checkpoint_sha256'):
            table = value.get(field)
            if not isinstance(table, dict):
                continue
            if field == 'parent_checkpoint_sha256' and not value.get('parent_directory'):
                self.rows.append(dict(id=f'{document}:{field}', status='invalid',
                                      detail='Parent checkpoint directory is absent'))
                continue
            base = local(value['parent_directory'], True) if field == 'parent_checkpoint_sha256' else document.parent
            for relative, digest in table.items():
                if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
                    continue
                path = Path(relative)
                if not path.is_absolute() and not relative.startswith(('build/', 'hw/', 'tools/', 'docs/')):
                    path = base / path
                self.hashes(document, {str(path): digest})
        if isinstance(value.get('path'),str) and isinstance(value.get('sha256'),str):
            self.hashes(document,{value['path']:value['sha256']})
        for key, expected in value.items():
            if isinstance(expected,dict) and isinstance(expected.get('sha256'),str) and '/' in key:
                self.hashes(document,{key:expected['sha256']})
            if (isinstance(expected, str) and re.fullmatch(r'[0-9a-f]{64}', expected)
                    and ('/' in key or (ROOT/key).is_file())):
                try:
                    path = local(key)
                except ValueError:
                    # Physical tool receipts also identify executables in the
                    # pinned image. No source or generated model lives there.
                    path = Path(key).resolve()
                    if not path.is_relative_to('/opt'):
                        self.rows.append(dict(id=f'{document}:{key}',status='invalid',
                                              detail='Path outside checkout or pinned tool installation'))
                        continue
                identity = (document, path, expected)
                if identity in self.checked:
                    continue
                self.checked.add(identity)
                if path not in self.digests:
                    if path.is_file():
                        with path.open('rb') as source:
                            self.digests[path] = hashlib.file_digest(source, 'sha256').hexdigest()
                    else:
                        self.digests[path] = None
                actual = self.digests[path]
                if actual != expected:
                    self.rows.append(dict(id=f'{document}:{key}', expected=expected, observed=actual,
                                          status='missing' if actual is None else 'stale',
                                          detail='Archived byte binding; model equivalence is audited separately'))
                if path.name == 'result.json':
                    self.document(path)
            elif key not in ('artifact_sha256', 'checkpoint_sha256', 'parent_checkpoint_sha256') and isinstance(expected, (dict, list)):
                self.hashes(document, expected)

    def document(self, path):
        path = local(path, True)
        if path in self.documents:
            return
        self.documents.add(path)
        try:
            self.hashes(path, json.loads(path.read_text()))
        except (OSError, ValueError, KeyError) as exc:
            self.rows.append(dict(id=str(path),status='missing' if not path.exists() else 'invalid',detail=str(exc)))

    def group(self, name, operation):
        try:
            detail = operation()
            if detail['status'] != 'pass':
                raise ValueError(detail.get('error',detail['status']))
            self.rows.append(dict(id=name,status='current',detail='Complete group collector passed'))
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            self.rows.append(dict(id=name,status='invalid',detail=str(exc)))


def report(manifest, emission, output):
    audit = Audit()
    try:
        if not manifest:
            raise FileNotFoundError('No USB acceptance manifest supplied')
        parent = json.loads(local(manifest, True).read_text())
        if set(parent) != {'schema','packet','sampling','physical'} or parent['schema'] != 1:
            raise ValueError('Invalid USB acceptance manifest')
        for group in ('packet','sampling','physical'):
            def check_group():
                path = local(parent[group], True)
                child = json.loads(path.read_text())
                if group == 'packet':
                    for key in ('receipts','anchors','sie_proof','sie_binding','sie_archive','full_size_simulation','cdc_binding'):
                        value = child.get(key, [])
                        for name in value if isinstance(value,list) else [value]:
                            audit.document(name)
                    result = collect(path, output/'packet')
                    # The joint packet audit can also fail in SIE/throughput.
                    # Preserve the independent model-to-assertion conclusion.
                    inventory = output/'packet/packet-audit/result.json'
                    if inventory.is_file():
                        packet = json.loads(inventory.read_text())
                        current = packet.get('audit',{}).get('status')=='pass'
                        audit.rows.append(dict(id='packet/independent-reset-model',
                            status='current' if current else 'invalid',
                            detail=dict(receipt=str(inventory),error=packet.get('error'),
                                        claim_count=len(packet.get('claims',[])),
                                        cdc_binding=child.get('cdc_binding'))))
                    return result
                if group == 'sampling':
                    for key in ('witness','witness_archive','context','sie_proof','sie_binding','sie_archive'):
                        audit.document(child[key])
                    hdl = sorted(emission.glob('*.sv')) + sorted(emission.glob('*.v'))
                    return sampling_evidence(path,'Usb',hdl)
                for key in ('seal','source','hold'):
                    audit.document(child[key])
                for name in ('composition.json','boundary-result.json'):
                    audit.document(local(child['bus'], True)/name)
                audit.document(local(child['physical'], True)/'inputs.json')
                for relative in local(child['async'], True).glob('*/async-boundary/result.json'):
                    audit.document(relative)
                seal = json.loads(local(child['seal'], True).read_text())
                (output/'deferred-usb-timing.json').write_text(json.dumps({
                    'scope':'historical USB route; deferred, not a fresh timing measurement',
                    'seal':child['seal'], 'worst_by_class':seal['worst_by_class'],
                    'corners':seal['corners']},indent=2)+'\n')
                return physical_evidence(path,emission,output/'physical')
            audit.group(group,check_group)
    except (OSError,ValueError,KeyError) as exc:
        for group in ('packet','sampling','physical'):
            audit.rows.append(dict(id=group,status='missing' if isinstance(exc,FileNotFoundError) else 'invalid',detail=str(exc)))
    return dict(bindings=audit.rows, archived_bindings_checked=len(audit.checked))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--acceptance-evidence', type=Path)
    parser.add_argument('--emission', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = local(args.output, True)
    output.mkdir(parents=True, exist_ok=False)
    result = report(args.acceptance_evidence,local(args.emission, True),output)
    (output/'result.json').write_text(json.dumps(result,indent=2)+'\n')
