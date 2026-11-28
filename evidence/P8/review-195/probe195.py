from pathlib import Path
import re, subprocess, tempfile
md=Path('manifests/sigstore/rollback.md').read_text()
block=re.search(r'^### 2\..*?^```sh\n(.*?)^```',md,re.M|re.S)[1]
with tempfile.TemporaryDirectory() as d:
    stub=Path(d)/'helm'; stub.write_text("#!/bin/sh\nprintf '%s\\0' \"$@\"\n"); stub.chmod(0o700)
    r=subprocess.run(['/bin/sh','-c',block],env={'PATH':d},capture_output=True,check=True)
    assert r.stdout==b'-n\0sigstore\0uninstall\0sigstore\0',r.stdout
    print(repr(r.stdout))
