#!/bin/bash
# #356 negative control: run the CURRENT offline matrix against the PRE-FIX window_lock.py.
#
# The point is not to break the package but to show that the new section H is not
# vacuous: on 52bc725 the successor's lock is deleted by an overlapping release,
# a direct `acquire` without --token-file succeeds (rc 0) and leaves a lock nobody
# can release, and there is no gate inode at all.
#
# usage: prefix-negative-control.sh <clean-clone-of-the-fixed-commit>
set -u
CLONE=${1:?usage: prefix-negative-control.sh <clean-clone>}
PREFIX_REV=${PREFIX_REV:-52bc725eb4737d09a491ceb0fc846f8b3447919c}
KIT=/tmp/p357-prefix-kit
R2=evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault
ROOTFS=${ROOTFS:-/root/pinned-curlimages-curl-935d9100/rootfs}

cd "$CLONE" || exit 2
rm -rf "$KIT" && cp -a manifests/sigstore/ct-enable "$KIT" || exit 2
git show "$PREFIX_REV:manifests/sigstore/ct-enable/window_lock.py" > "$KIT/window_lock.py" || exit 2
echo "# window_lock.py under test: $PREFIX_REV (pre-fix), test matrix: $(git rev-parse HEAD)"
exec python3 manifests/sigstore/ct-enable/test_package_327.py --kit "$KIT" \
    --package-dir "$R2" --pre-dir "$R2" --pinned-rootfs "$ROOTFS"