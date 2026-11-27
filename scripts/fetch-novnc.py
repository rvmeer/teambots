"""Download noVNC (core/ and vendor/ only, the ES modules the screen viewer imports) into the directory given.
Used by the Dockerfile; NOVNC_VERSION and NOVNC_SHA256 come from its build args."""
import hashlib
import io
import os
import sys
import tarfile
import urllib.request

version, sha = os.environ["NOVNC_VERSION"], os.environ["NOVNC_SHA256"]
data = urllib.request.urlopen(f"https://github.com/novnc/noVNC/archive/refs/tags/v{version}.tar.gz",
                              timeout=120).read()
if hashlib.sha256(data).hexdigest() != sha:
    sys.exit("noVNC: checksum klopt niet")
with tarfile.open(fileobj=io.BytesIO(data)) as tar:
    for m in tar.getmembers():
        rest = m.name.split("/", 1)[1] if "/" in m.name else ""
        if rest.split("/")[0] in ("core", "vendor") or rest == "LICENSE.txt":
            m.name = rest
            tar.extract(m, sys.argv[1], filter="data")
if not os.path.isfile(os.path.join(sys.argv[1], "core", "rfb.js")):
    sys.exit("noVNC: core/rfb.js ontbreekt")
