"""Run with python3 test_extractor.py; no network or container runtime required."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

EXTRACTOR = Path(__file__).resolve().parents[3] / 'portal/tools/forgejo-subject-fulcio/extract-fulcio-binary.py'
TARGET = 'usr/bin/fulcio-server'
PAYLOAD = b'benign final fixture\n'
OCI = 'application/vnd.oci.image.'
PLATFORM = {'os': 'linux', 'architecture': 'amd64'}


def tar(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as archive:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return buf.getvalue()


def encoded(obj):
    return json.dumps(obj, sort_keys=True).encode()


def fixture(path, hits):
    files = {'oci-layout': encoded({'imageLayoutVersion': '1.0.0'})}

    def blob(kind, data):
        digest = hashlib.sha256(data).hexdigest()
        files['blobs/sha256/' + digest] = data
        return {'mediaType': OCI + kind, 'size': len(data), 'digest': 'sha256:' + digest}

    layers = []
    for i in range(2):
        entries = {f'note-{i}': b'ordinary file\n'}
        if i in hits:
            entries[TARGET] = PAYLOAD if i == 1 else b'benign base fixture\n'
        layers.append(blob('layer.v1.tar', tar(entries)))
    config = blob('config.v1+json', encoded({**PLATFORM, 'config': {'Entrypoint': ['/' + TARGET]},
                  'rootfs': {'type': 'layers', 'diff_ids': [x['digest'] for x in layers]}}))
    manifest = blob('manifest.v1+json', encoded({'schemaVersion': 2, 'mediaType': OCI + 'manifest.v1+json',
                    'config': config, 'layers': layers}))
    files['index.json'] = encoded({'schemaVersion': 2, 'manifests': [{**manifest, 'platform': PLATFORM}]})
    path.write_bytes(tar(files))


class PlacementTest(unittest.TestCase):
    def test_placement(self):
        print(f'extractor={EXTRACTOR} sha256={hashlib.sha256(EXTRACTOR.read_bytes()).hexdigest()}', flush=True)
        for name, hits, reason in [
            ('final', (1,), None),
            ('duplicate across layers', (0, 1), f'ambiguous entrypoint {TARGET} present in layers [0, 1]'),
            ('absent', (), f'entrypoint {TARGET} not found as a regular file in any layer'),
            ('nonfinal', (0,), f'entrypoint {TARGET} is in layer 0, not the final COPY layer 1'),
        ]:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as scratch:
                image, out = Path(scratch) / 'image.tar', Path(scratch) / 'out'
                fixture(image, hits)
                run = subprocess.run([sys.executable, str(EXTRACTOR), str(image), str(out)],
                                     capture_output=True, text=True, timeout=15)
                print(f'{name}: rc={run.returncode}\n{run.stdout}{run.stderr}', flush=True)
                if reason is None:
                    self.assertEqual(run.returncode, 0)
                    report = json.loads(run.stdout)
                    self.assertEqual(report['binary_layer_index'], 1)
                    self.assertEqual(report['binary_sha256'], hashlib.sha256(PAYLOAD).hexdigest())
                    self.assertEqual((out / 'fulcio-server').read_bytes(), PAYLOAD)
                else:
                    self.assertNotEqual(run.returncode, 0)
                    self.assertIn('EXTRACT ERROR: ' + reason, run.stderr)
                    self.assertFalse((out / 'fulcio-server').exists())
                print(f'PASS: {name}', flush=True)


if __name__ == '__main__':
    unittest.main()
