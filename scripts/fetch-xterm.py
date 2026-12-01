"""Download xterm.js and its fit addon (npm tarballs, ES modules + css) into the directory given.
Used by the Dockerfile; the versions and checksums come from its build args."""
import hashlib
import io
import os
import sys
import tarfile
import urllib.request

PACKAGES = (("@xterm/xterm", "xterm", "XTERM", "xterm"), ("@xterm/addon-fit", "addon-fit", "XTERM_FIT", "addon-fit"))
out = sys.argv[1]
for name, base, env, sub in PACKAGES:
    version, sha = os.environ[env + "_VERSION"], os.environ[env + "_SHA256"]
    data = urllib.request.urlopen(f"https://registry.npmjs.org/{name}/-/{base}-{version}.tgz", timeout=120).read()
    if hashlib.sha256(data).hexdigest() != sha:
        sys.exit(f"{name}: checksum klopt niet")
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for m in tar.getmembers():
            rest = m.name.split("/", 1)[1] if "/" in m.name else ""
            if m.isfile() and rest.endswith((".mjs", ".css", "LICENSE")) and rest.split("/")[0] in ("lib", "css", "LICENSE"):
                m.name = f"{sub}/{rest}"
                tar.extract(m, out, filter="data")
for f in ("xterm/lib/xterm.mjs", "xterm/css/xterm.css", "addon-fit/lib/addon-fit.mjs"):
    if not os.path.isfile(os.path.join(out, f)):
        sys.exit(f"xterm: {f} ontbreekt")
