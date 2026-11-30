"""A project computer built from a repo's devcontainer.json (decision 034).

Per project a TeamBots admin can name one repo (Beheer). TeamBots then reads `.devcontainer/devcontainer.json` (or
`.devcontainer.json`) from the last fetched default branch in the project computer's clone /workspace/repos/<repo>,
and builds an image with ACR Tasks:

1. only `image`, or `build.dockerfile` (+ `context`, `args`, `target`), and `features` are taken over. Everything
   else (privileged, runArgs, mounts, capAdd, securityOpt, the lifecycle scripts, ...) is ignored, so a repo cannot
   open up the sandbox: sandboxd starts every project computer with the same limits;
2. features are fetched here, by the app, only from TB_DEVCONTAINER_FEATURE_REGISTRIES (or from the repo itself);
3. on top comes the fixed TeamBots layer (devcontainer_layer.sh): user bot (uid 1000), tmux, git, Claude Code,
   tb-worktree, tb-browser, tb-sshd. Only Debian or Ubuntu images; for others the build fails.

The tag is a hash of the .devcontainer tree (and the build context), the layer and the repo: only a change there
builds again. A project's image is `<acr>/tb-devcontainer/p<id>:<repo>-<hash>`; sandboxd runs only that project's
own images. A failed build leaves the project on its last good image (or the standard one) and posts a notice with
the end of the build log in the project's most recent chat.
"""
import asyncio
import base64
import hashlib
import io
import json
import logging
import posixpath
import re
import shlex
import tarfile
import time
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import httpx
from sqlmodel import Session, select

from . import config, db, events

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
LAYER = Path(__file__).resolve().parent / "devcontainer_layer.sh"
SANDBOX_FILES = ("tb-worktree", "tb-browser", "tb-sshd", "sshd_config")
CONFIG_PATHS = (".devcontainer/devcontainer.json", ".devcontainer.json")
TAKEN = ("image", "build", "features")
API = "2019-06-01-preview"
MAX_SOURCE_BYTES = 50 * 1024 * 1024
MAX_FEATURE_BYTES = 20 * 1024 * 1024
MAX_FEATURES = 20
BUILD_TIMEOUT = 3600  # seconds for the whole ACR run
POLL_SECONDS = 15
CHECK_SECONDS = 600  # how often a project's .devcontainer is compared with its image
LOG_TAIL = 60  # lines of the build log in the chat notice

_IMAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,250}$")
_PATH = re.compile(r"^[A-Za-z0-9._/@+-]*$")
_ARG_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,99}$")
_ARG_VALUE = re.compile(r"^[A-Za-z0-9._/*:@+=,~^-]{0,200}$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,99}$")
_FEATURE = re.compile(r"^(?P<host>[a-z0-9.-]+(?::\d+)?)/(?P<repo>[a-z0-9._/-]+?)"
                      r"(?::(?P<tag>[A-Za-z0-9._-]{1,128})|@(?P<digest>sha256:[0-9a-f]{64}))?$")
REPO_NAME = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._ -]{0,99}$")


class DevcontainerError(Exception):
    """Something in the repo or the build that the team has to fix; the message goes to the chat."""


def enabled() -> bool:
    return config.SANDBOX_BACKEND == "docker" and bool(config.ACR_ID and config.ACR_SERVER)


# ---------------------------------------------------------------------------------------------------------- parsing

def parse_jsonc(text: str) -> dict:
    """devcontainer.json is JSON with comments and trailing commas."""
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        elif c == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "]}":
                i += 1
                continue
            out.append(c)
        else:
            out.append(c)
        i += 1
    try:
        data = json.loads("".join(out))
    except ValueError as e:
        raise DevcontainerError(f"devcontainer.json is geen geldige JSON: {e}")
    if not isinstance(data, dict):
        raise DevcontainerError("devcontainer.json is geen object")
    return data


def _rel(base: str, path: str, what: str) -> str:
    """A path from devcontainer.json, relative to its folder, as a path in the repo ("" is the root)."""
    if not isinstance(path, str) or "${" in path or "\\" in path or path.startswith("/"):
        raise DevcontainerError(f"{what}: alleen een pad relatief aan devcontainer.json ({path!r})")
    p = posixpath.normpath(posixpath.join(base, path))
    if p == ".":
        return ""
    if p == ".." or p.startswith("../") or not _PATH.match(p):
        raise DevcontainerError(f"{what} valt buiten de repo of heeft vreemde tekens: {path!r}")
    return p


@dataclass
class Spec:
    config_path: str
    image: str = ""
    dockerfile: str = ""  # repo-relative
    context: str = ""  # repo-relative, "" is the repo root
    args: dict = field(default_factory=dict)
    target: str = ""
    features: list = field(default_factory=list)  # [(ref, options)]; a local ref is a repo path starting with "./"
    ignored: list = field(default_factory=list)  # keys of devcontainer.json TeamBots does not take over


def spec_from(config_path: str, data: dict) -> Spec:
    base = posixpath.dirname(config_path)
    spec = Spec(config_path, ignored=sorted(k for k in data if k not in TAKEN and k != "name" and k != "$schema"))
    build = data.get("build")
    if data.get("dockerFile") and not build:  # the old spelling
        build = {"dockerfile": data["dockerFile"], "context": data.get("context", ".")}
    if build:
        if not isinstance(build, dict) or not build.get("dockerfile"):
            raise DevcontainerError("build heeft geen dockerfile")
        spec.dockerfile = _rel(base, build["dockerfile"], "build.dockerfile")
        spec.context = _rel(base, build.get("context", "."), "build.context")
        args = build.get("args") or {}
        if not isinstance(args, dict):
            raise DevcontainerError("build.args is geen object")
        for k, v in args.items():
            v = str(v)
            if not _ARG_NAME.match(k) or not _ARG_VALUE.match(v):
                raise DevcontainerError(f"build.args.{k}: alleen letters, cijfers en ._/*:@+=,~^- ({v!r})")
            spec.args[k] = v
        target = build.get("target") or ""
        if target and not _ARG_NAME.match(target.replace("-", "_").replace(".", "_")):
            raise DevcontainerError(f"build.target ongeldig: {target!r}")
        spec.target = target
    elif data.get("image"):
        image = data["image"]
        if not isinstance(image, str) or "${" in image or not _IMAGE.match(image):
            raise DevcontainerError(f"image ongeldig: {image!r}")
        spec.image = image
    else:
        raise DevcontainerError("devcontainer.json heeft geen image en geen build (docker compose wordt niet "
                                "ondersteund)")
    features = data.get("features") or {}
    if not isinstance(features, dict):
        raise DevcontainerError("features is geen object")
    if len(features) > MAX_FEATURES:
        raise DevcontainerError(f"meer dan {MAX_FEATURES} features")
    for ref, opts in features.items():
        if opts is False:
            continue
        if isinstance(opts, str):
            opts = {"version": opts}
        elif opts is True or opts is None:
            opts = {}
        elif not isinstance(opts, dict):
            raise DevcontainerError(f"feature {ref}: opties zijn geen object")
        if ref.startswith("./") or ref.startswith("../"):
            spec.features.append(("./" + _rel(base, ref, f"feature {ref}"), opts))
        else:
            m = _FEATURE.match(ref)
            if not m:
                raise DevcontainerError(f"feature {ref}: alleen OCI-features (host/pad:tag) of een map in de repo")
            if m["host"] not in config.DEVCONTAINER_FEATURE_REGISTRIES:
                raise DevcontainerError(f"feature {ref}: registry {m['host']} staat niet in de lijst "
                                        f"({', '.join(config.DEVCONTAINER_FEATURE_REGISTRIES)})")
            spec.features.append((ref, opts))
    return spec


def feature_env_name(option: str) -> str:
    """Option id to the environment variable install.sh gets, as in the devcontainer spec."""
    return re.sub(r"^[\d_]+", "_", re.sub(r"[^\w_]", "_", option)).upper()


def _env_value(v) -> str:
    return ("true" if v else "false") if isinstance(v, bool) else str(v)


# --------------------------------------------------------------------------------------------- reading the repo

@dataclass
class Source:
    """What a build needs from the repo, read from the project computer's clone."""
    repo: str
    commit: str
    spec: Spec
    key: str  # changes when .devcontainer, the build context or the TeamBots layer changes


async def _git(sb, project_id: int, repo: str, *args: str, timeout: float = 60) -> str:
    r = await sb.run(project_id, ["git", "-C", f"repos/{repo}", *args], None, {}, timeout)
    if r.exit_code != 0:
        raise DevcontainerError(f"git {' '.join(args[:2])} in repos/{repo} mislukte: {r.output.strip()[-300:]}")
    return r.output


async def _default_commit(sb, project_id: int, repo: str) -> str:
    for ref in ("origin/HEAD", "origin/main", "origin/master"):
        r = await sb.run(project_id, ["git", "-C", f"repos/{repo}", "rev-parse", "--verify", "-q",
                                      f"{ref}^{{commit}}"], None, {}, 30)
        if r.exit_code == 0 and re.fullmatch(r"[0-9a-f]{40,64}", r.output.strip()):
            return r.output.strip()
    raise DevcontainerError(f"geen clone van {repo} met origin/main in /workspace/repos/{repo}; laat een bot de "
                            "repo eerst clonen")


def layer_hash() -> str:
    h = hashlib.sha256(LAYER.read_bytes())
    for name in SANDBOX_FILES:
        h.update((ROOT / "sandbox" / name).read_bytes())
    h.update(json.dumps(_layer_versions(), sort_keys=True).encode())
    return h.hexdigest()


def _layer_versions() -> dict:
    """Browser versions from sandbox/Dockerfile, so both kinds of project computer have the same."""
    text = (ROOT / "sandbox" / "Dockerfile").read_text()

    def find(pattern: str) -> str:
        m = re.search(pattern, text)
        if not m:
            raise RuntimeError(f"{pattern} niet gevonden in sandbox/Dockerfile")
        return m.group(1)
    return {"DRAWIO_VERSION": find(r"ARG DRAWIO_VERSION=(\S+)"),
            "DRAWIO_VIEWER_SHA256": find(r"ARG DRAWIO_VIEWER_SHA256=([0-9a-f]{64})"),
            "PLAYWRIGHT_VERSION": find(r"playwright==([0-9.]+)")}


async def read_source(sb, project_id: int, repo: str) -> Source:
    if not REPO_NAME.match(repo) or ".." in repo:
        raise DevcontainerError(f"ongeldige reponaam: {repo!r}")
    commit = await _default_commit(sb, project_id, repo)
    config_path = ""
    for p in CONFIG_PATHS:
        r = await sb.run(project_id, ["git", "-C", f"repos/{repo}", "cat-file", "-e", f"{commit}:{p}"], None, {}, 30)
        if r.exit_code == 0:
            config_path = p
            break
    if not config_path:
        raise DevcontainerError(f"{repo} heeft geen .devcontainer/devcontainer.json op de standaardbranch")
    spec = spec_from(config_path, parse_jsonc(await _git(sb, project_id, repo, "show", f"{commit}:{config_path}")))
    trees = [config_path if posixpath.dirname(config_path) == "" else posixpath.dirname(config_path)]
    if spec.dockerfile:
        trees += [spec.context, spec.dockerfile]
    trees += [ref[2:] for ref, _ in spec.features if ref.startswith("./")]
    h = hashlib.sha256(f"{repo}\n{layer_hash()}\n".encode())
    for t in trees:
        h.update((await _git(sb, project_id, repo, "rev-parse", f"{commit}:{t}" if t else f"{commit}^{{tree}}"))
                 .strip().encode())
    return Source(repo, commit, spec, h.hexdigest()[:20])


async def _archive(sb, project_id: int, src: Source) -> bytes:
    """git archive of the paths the build needs, as tar.gz, prefixed src/."""
    spec = src.spec
    paths = [spec.config_path] + [ref[2:] for ref, _ in spec.features if ref.startswith("./")]
    if spec.dockerfile:
        paths = [] if spec.context == "" else paths + [spec.context, spec.dockerfile]
    out = f".cache/tb-devcontainer-{src.key}.tar.gz"
    await sb.run(project_id, ["mkdir", "-p", ".cache"], None, {}, 30)
    try:
        await _git(sb, project_id, src.repo, "archive", "--format=tar.gz", "--prefix=src/", "-o", f"../../{out}",
                   src.commit, "--", *paths, timeout=300)
        size = await sb.run(project_id, ["stat", "-c", "%s", out], None, {}, 30)
        if size.exit_code != 0 or int(size.output.strip() or 0) > MAX_SOURCE_BYTES:
            raise DevcontainerError(f"de build context is groter dan {MAX_SOURCE_BYTES // 1024 // 1024} MB")
        return await sb.read_file(project_id, out)
    finally:
        try:
            await sb.delete_file(project_id, out)
        except Exception:
            pass


# -------------------------------------------------------------------------------------------------------- features

async def _registry_get(client: httpx.AsyncClient, host: str, path: str, accept: str, token: list) -> httpx.Response:
    """GET on an OCI registry; on 401 an anonymous pull token from the realm it names (same allowlist)."""
    headers = {"Accept": accept}
    if token:
        headers["Authorization"] = f"Bearer {token[0]}"
    r = await client.get(f"https://{host}{path}", headers=headers)
    if r.status_code == 401 and not token:
        params = dict(re.findall(r'(\w+)="([^"]*)"', r.headers.get("www-authenticate", "")))
        realm = params.pop("realm", "")
        realm_host = httpx.URL(realm).host if realm.startswith("https://") else ""
        if realm_host not in config.DEVCONTAINER_FEATURE_REGISTRIES:
            raise DevcontainerError(f"{host} vraagt om inloggen bij {realm or 'onbekend'}")
        t = await client.get(realm, params=params)
        t.raise_for_status()
        token.append(t.json().get("token") or t.json().get("access_token") or "")
        headers["Authorization"] = f"Bearer {token[0]}"
        r = await client.get(f"https://{host}{path}", headers=headers)
    return r


async def fetch_feature(client: httpx.AsyncClient, ref: str) -> bytes:
    """The tar of an OCI feature (its one layer), checked against the digest in the manifest."""
    m = _FEATURE.match(ref)
    host, repo, tag = m["host"], m["repo"], m["digest"] or m["tag"] or "latest"
    token: list = []
    r = await _registry_get(client, host, f"/v2/{repo}/manifests/{tag}",
                            "application/vnd.oci.image.manifest.v1+json", token)
    if r.status_code != 200:
        raise DevcontainerError(f"feature {ref}: manifest niet gevonden ({r.status_code})")
    layers = r.json().get("layers") or []
    if not layers:
        raise DevcontainerError(f"feature {ref}: manifest zonder laag")
    digest, size = layers[0].get("digest", ""), int(layers[0].get("size") or 0)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest) or size > MAX_FEATURE_BYTES:
        raise DevcontainerError(f"feature {ref}: onverwachte laag")
    b = await _registry_get(client, host, f"/v2/{repo}/blobs/{digest}", "*/*", token)
    if b.status_code != 200 or len(b.content) > MAX_FEATURE_BYTES:
        raise DevcontainerError(f"feature {ref}: laag niet op te halen ({b.status_code})")
    if "sha256:" + hashlib.sha256(b.content).hexdigest() != digest:
        raise DevcontainerError(f"feature {ref}: digest klopt niet")
    return b.content


def _safe_name(name: str) -> str | None:
    while name.startswith("./"):
        name = name[2:]
    name = posixpath.normpath(name)
    if name in (".", "") or name.startswith("/") or name == ".." or name.startswith("../"):
        return None
    return name


def _feature_files(tar_bytes: bytes, prefix: str = "") -> dict[str, tuple[bytes, int]]:
    """Regular files of a tar (under prefix), name -> (data, mode). Links and odd paths are skipped."""
    files = {}
    with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as t:
        for mem in t.getmembers():
            if not mem.isfile():
                continue
            name = _safe_name(mem.name)
            if name is None or (prefix and not name.startswith(prefix + "/")):
                continue
            files[name[len(prefix) + 1:] if prefix else name] = (t.extractfile(mem).read(), mem.mode & 0o755)
    return files


def _feature_dir(ref: str, files: dict, options: dict) -> tuple[dict, dict]:
    """Files for tb/features/NN plus the containerEnv of the feature."""
    if "install.sh" not in files or "devcontainer-feature.json" not in files:
        raise DevcontainerError(f"feature {ref}: geen install.sh of devcontainer-feature.json")
    meta = parse_jsonc(files["devcontainer-feature.json"][0].decode("utf-8", "replace"))
    env = {}
    for opt, d in (meta.get("options") or {}).items():
        if isinstance(d, dict) and "default" in d:
            env[feature_env_name(opt)] = _env_value(d["default"])
    for opt, v in options.items():
        env[feature_env_name(opt)] = _env_value(v)
    env.update(_REMOTE_USER="bot", _REMOTE_USER_HOME="/home/bot", _CONTAINER_USER="bot",
               _CONTAINER_USER_HOME="/home/bot")
    lines = "".join(f"{k}={shlex.quote(v)}\n" for k, v in env.items() if _ENV_NAME.match(k))
    out = dict(files)
    out["tb-env"] = (lines.encode(), 0o644)
    out["tb-id"] = (ref.encode(), 0o644)
    container_env = meta.get("containerEnv") or {}
    if not isinstance(container_env, dict) or any(not _ENV_NAME.match(k) or "\n" in str(v)
                                                    for k, v in container_env.items()):
        raise DevcontainerError(f"feature {ref}: ongeldige containerEnv")
    return out, {k: str(v) for k, v in container_env.items()}


# ---------------------------------------------------------------------------------------------- build context

def dockerfile(container_env: dict) -> str:
    versions = " ".join(f"{k}={v}" for k, v in _layer_versions().items())
    env = "".join(f"ENV {k}={json.dumps(v)}\n" for k, v in container_env.items())
    return f"""# Generated by TeamBots (app/devcontainer.py): the repo's image + its features + the TeamBots layer
ARG BASE
FROM $BASE
USER root
ENTRYPOINT []
COPY tb/ /tmp/tb/
RUN sh /tmp/tb/layer.sh user
RUN sh /tmp/tb/layer.sh features
{env}ENV PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright
RUN {versions} sh /tmp/tb/layer.sh tools && rm -rf /tmp/tb
USER bot
WORKDIR /workspace
CMD ["sleep", "infinity"]
"""


def _add(t: tarfile.TarFile, name: str, data: bytes, mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime = len(data), mode, 0
    t.addfile(info, io.BytesIO(data))


async def build_context(src: Source, archive: bytes, client: httpx.AsyncClient | None = None) -> bytes:
    """tar.gz with src/ (from the repo) and tb/ (layer, scripts, features, Dockerfile)."""
    out = io.BytesIO()
    container_env: dict = {}
    own_client = client is None
    client = client or httpx.AsyncClient(timeout=60, follow_redirects=True)
    try:
        with tarfile.open(fileobj=out, mode="w:gz") as t:
            with tarfile.open(fileobj=io.BytesIO(archive)) as a:
                for mem in a.getmembers():
                    if mem.isfile() or mem.isdir() or mem.issym():
                        name = _safe_name(mem.name)
                        if name is None or (name != "src" and not name.startswith("src/")):
                            continue
                        mem.name = name
                        t.addfile(mem, a.extractfile(mem) if mem.isfile() else None)
            for i, (ref, options) in enumerate(src.spec.features):
                if ref.startswith("./"):
                    files = _feature_files(archive, "src/" + ref[2:])
                else:
                    files = _feature_files(await fetch_feature(client, ref))
                files, env = _feature_dir(ref, files, options)
                container_env.update(env)
                for name, (data, mode) in files.items():
                    _add(t, f"tb/features/{i:02d}/{name}", data, mode or 0o644)
            _add(t, "tb/layer.sh", LAYER.read_bytes(), 0o755)
            for name in SANDBOX_FILES:
                _add(t, f"tb/{name}", (ROOT / "sandbox" / name).read_bytes(), 0o755)
            _add(t, "tb/Dockerfile", dockerfile(container_env).encode())
    finally:
        if own_client:
            await client.aclose()
    return out.getvalue()


def image_ref(project_id: int, src: Source) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", src.repo.lower()).strip("-.")[:60] or "repo"
    return f"{config.ACR_SERVER}/tb-devcontainer/p{int(project_id)}:{slug}-{src.key}"


def task_yaml(project_id: int, src: Source) -> str:
    """The ACR Tasks run: the repo's Dockerfile (if any), then the TeamBots layer on top, then push."""
    spec, ref = src.spec, image_ref(project_id, src)
    steps = []
    base = spec.image
    if spec.dockerfile:
        base = f"tb-devcontainer-base-{src.key}"
        args = "".join(f" --build-arg {k}={v}" for k, v in spec.args.items())
        target = f" --target {spec.target}" if spec.target else ""
        context = f"src/{spec.context}" if spec.context else "src"
        steps.append(f"  - id: repo\n    build: -t {base} -f src/{spec.dockerfile}{target}{args} {context}\n"
                     f"    timeout: 2400\n")
    steps.append(f"  - id: teambots\n    build: -t {ref} -f tb/Dockerfile --build-arg BASE={base} .\n"
                 f"    timeout: 2400\n")
    steps.append(f"  - push: [\"{ref}\"]\n    timeout: 900\n")
    return "version: v1.1.0\nsteps:\n" + "".join(steps)


# -------------------------------------------------------------------------------------------------------- ACR

def _credential():
    from azure.identity import DefaultAzureCredential
    return DefaultAzureCredential()


async def _arm_token() -> str:
    return (await asyncio.to_thread(_credential().get_token, "https://management.azure.com/.default")).token


async def _arm(client: httpx.AsyncClient, method: str, path: str, **kw) -> httpx.Response:
    url = f"https://management.azure.com{config.ACR_ID}/{path}"
    r = await client.request(method, url, params={"api-version": API},
                             headers={"Authorization": f"Bearer {await _arm_token()}"}, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"ACR {path}: {r.status_code} {r.text[:300]}")
    return r


async def _schedule(client: httpx.AsyncClient, context: bytes, task: str) -> str:
    up = (await _arm(client, "POST", "listBuildSourceUploadUrl")).json()
    r = await client.put(up["uploadUrl"], content=context, headers={"x-ms-blob-type": "BlockBlob"})
    if r.status_code >= 400:
        raise RuntimeError(f"upload van de build context mislukte: {r.status_code}")
    body = {"type": "EncodedTaskRunRequest", "encodedTaskContent": base64.b64encode(task.encode()).decode(),
            "sourceLocation": up["relativePath"], "platform": {"os": "Linux", "architecture": "amd64"},
            "timeout": BUILD_TIMEOUT, "isArchiveEnabled": False}
    r = await _arm(client, "POST", "scheduleRun", json=body)
    run_id = (r.json() if r.content else {}).get("properties", {}).get("runId")
    poll = r.headers.get("location")
    deadline = time.monotonic() + 120
    while not run_id and poll and time.monotonic() < deadline:
        await asyncio.sleep(3)
        p = await client.get(poll, headers={"Authorization": f"Bearer {await _arm_token()}"})
        if p.status_code == 200 and p.content:
            run_id = p.json().get("properties", {}).get("runId")
    if not run_id:
        raise RuntimeError("ACR gaf geen run id terug")
    return run_id


async def _wait(client: httpx.AsyncClient, run_id: str) -> str:
    deadline = time.monotonic() + BUILD_TIMEOUT + 600
    while time.monotonic() < deadline:
        status = (await _arm(client, "GET", f"runs/{run_id}")).json().get("properties", {}).get("status", "")
        if status in ("Succeeded", "Failed", "Canceled", "Error", "Timeout"):
            return status
        await asyncio.sleep(POLL_SECONDS)
    return "Timeout"


async def _log_tail(client: httpx.AsyncClient, run_id: str) -> str:
    try:
        link = (await _arm(client, "POST", f"runs/{run_id}/listLogSasUrl")).json()["logLink"]
        text = (await client.get(link)).text
    except Exception as e:
        return f"(bouwlog niet op te halen: {e})"
    return "\n".join(text.rstrip().splitlines()[-LOG_TAIL:])


_registry_token: tuple[str, float] = ("", 0.0)


async def registry_token() -> str:
    """An ACR refresh token (about 3 hours) for sandboxd's docker pull, from the app's managed identity."""
    global _registry_token
    if _registry_token[0] and time.monotonic() < _registry_token[1]:
        return _registry_token[0]
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"https://{config.ACR_SERVER}/oauth2/exchange",
                         data={"grant_type": "access_token", "service": config.ACR_SERVER,
                               "tenant": config.TENANT_ID, "access_token": await _arm_token()})
        r.raise_for_status()
    _registry_token = (r.json()["refresh_token"], time.monotonic() + 2 * 3600)
    return _registry_token[0]


# ------------------------------------------------------------------------------------------------ orchestration

_tasks: dict[int, asyncio.Task] = {}
_checked: dict[int, float] = {}


def building(project_id: int) -> bool:
    t = _tasks.get(project_id)
    return t is not None and not t.done()


def status(p: db.Project) -> dict:
    return {"enabled": enabled(), "repo": p.devcontainer_repo, "image": p.devcontainer_image,
            "status": "building" if building(p.id) else p.devcontainer_status, "error": p.devcontainer_error}


def _save(project_id: int, **changes) -> db.Project | None:
    with Session(db.get_engine()) as session:
        p = session.get(db.Project, project_id)
        if p is None:
            return None
        for k, v in changes.items():
            setattr(p, k, v)
        session.add(p)
        session.commit()
        session.refresh(p)
    events.publish(project_id, {"type": "project"})
    return p


def notify(project_id: int, text: str) -> None:
    """A notice in the project's most recently active chat."""
    from . import agent
    with Session(db.get_engine()) as session:
        chat_id = session.exec(
            select(db.Message.chat_id).join(db.Chat, db.Chat.id == db.Message.chat_id)
            .where(db.Chat.project_id == project_id, db.Chat.archived_at == None,  # noqa: E711
                   db.Chat.deleted_at == None).order_by(db.Message.id.desc()).limit(1)).first()  # noqa: E711
        if chat_id is None:
            chat_id = session.exec(select(db.Chat.id).where(
                db.Chat.project_id == project_id, db.Chat.archived_at == None,  # noqa: E711
                db.Chat.deleted_at == None).order_by(db.Chat.id.desc()).limit(1)).first()  # noqa: E711
        if chat_id is None:
            return
        agent.add_message(session, project_id, chat_id=chat_id, kind="notice", content=text,
                          meta={"devcontainer": True})


async def push_image(project_id: int, image: str) -> None:
    """Tell sandboxd which image this project's computer gets (empty: the standard one); it pulls it first."""
    from .sandbox import get_sandbox
    token = await registry_token() if image else ""
    await get_sandbox().set_image(project_id, image, token)


async def check(project_id: int, force: bool = False) -> bool:
    """Compare the repo's .devcontainer with the project's image and start a build when it changed (or force).
    Returns whether a build started. Needs the project computer (the clone is there)."""
    if not enabled() or building(project_id):
        return False
    with Session(db.get_engine()) as session:
        p = session.get(db.Project, project_id)
        if p is None or p.archived_at is not None or not p.devcontainer_repo:
            return False
        repo, key, old_status, old_error = (p.devcontainer_repo, p.devcontainer_key, p.devcontainer_status,
                                            p.devcontainer_error)
    _checked[project_id] = time.monotonic()
    from .sandbox import get_sandbox
    sb = get_sandbox()
    try:
        src = await read_source(sb, project_id, repo)
    except DevcontainerError as e:
        if (old_status, old_error) != ("failed", str(e)):
            _save(project_id, devcontainer_status="failed", devcontainer_error=str(e), devcontainer_key="")
            notify(project_id, f"De projectcomputer kon niet uit **{repo}** gebouwd worden: {e}")
        return False
    if src.key == key and not force:
        return False
    _save(project_id, devcontainer_status="building", devcontainer_error="", devcontainer_key=src.key)
    _tasks[project_id] = asyncio.create_task(_build(project_id, src))
    return True


async def _build(project_id: int, src: Source) -> None:
    from .sandbox import get_sandbox
    ref = image_ref(project_id, src)
    try:
        archive = await _archive(get_sandbox(), project_id, src)
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
            context = await build_context(src, archive, client)
            run_id = await _schedule(client, context, task_yaml(project_id, src))
            log.info("project %s: devcontainer build %s for %s", project_id, run_id, ref)
            result = await _wait(client, run_id)
            tail = "" if result == "Succeeded" else await _log_tail(client, run_id)
    except DevcontainerError as e:
        result, tail, run_id = "Failed", str(e), ""
    except Exception as e:
        log.exception("project %s: devcontainer build failed", project_id)
        result, tail, run_id = "Error", str(e), ""
    if result != "Succeeded":
        # Only the reason for Beheer (admins see no project content); the log goes to the project's chat
        reason = tail.splitlines()[-1][:300] if run_id == "" and tail else f"ACR-run {run_id}: {result}"
        p = _save(project_id, devcontainer_status="failed", devcontainer_error=reason)
        fallback = (f"Hij blijft op het vorige image ({p.devcontainer_image.rsplit(':', 1)[-1]})"
                    if p and p.devcontainer_image else "Hij start met het standaardimage")
        notify(project_id, f"Het bouwen van de projectcomputer uit **{src.repo}** ({src.commit[:8]}) is mislukt "
                           f"({result}{f', run {run_id}' if run_id else ''}). {fallback}.\n\n```\n{tail[-6000:]}\n```")
        return
    _save(project_id, devcontainer_status="ok", devcontainer_error="", devcontainer_image=ref)
    try:
        await push_image(project_id, ref)
    except Exception:
        log.exception("project %s: could not hand the new image to sandboxd", project_id)
    ignored = src.spec.ignored
    notify(project_id, f"De projectcomputer is gebouwd uit **{src.repo}** ({src.commit[:8]}). Hij start op het "
                       "nieuwe image zodra er geen bot meer werkt; bestanden in /workspace blijven."
                       + (f"\n\nNiet overgenomen uit devcontainer.json: {', '.join(ignored)}." if ignored else ""))


async def set_repo(project_id: int, repo: str) -> db.Project:
    """The admin's setting: a repo turns it on (and builds), empty turns it off (back to the standard image)."""
    repo = repo.strip()
    if repo and (not REPO_NAME.match(repo) or ".." in repo):
        raise ValueError("ongeldige reponaam")
    t = _tasks.pop(project_id, None)
    if t is not None and not t.done():
        t.cancel()
    p = _save(project_id, devcontainer_repo=repo, devcontainer_key="", devcontainer_status="",
              devcontainer_error="", **({} if repo else {"devcontainer_image": ""}))
    if not repo:
        await push_image(project_id, "")
    return p


async def check_all() -> None:
    """The idle loop: sandboxd learns the images again (it keeps no state, the pull token expires), and projects
    in use whose .devcontainer may have changed are checked."""
    if not enabled():
        return
    with Session(db.get_engine()) as session:
        rows = session.exec(select(db.Project).where(db.Project.archived_at == None,  # noqa: E711
                                                     db.Project.devcontainer_repo != "")).all()
    for p in rows:
        try:
            await push_image(p.id, p.devcontainer_image)
            recent = p.last_used_at is not None and db.naive_utc(p.last_used_at) > \
                db.naive_utc(db.now() - timedelta(minutes=config.IDLE_MINUTES))
            if recent and time.monotonic() - _checked.get(p.id, -1e9) >= CHECK_SECONDS:
                await check(p.id)
        except Exception:
            log.exception("devcontainer check of project %s failed", p.id)


def reset_interrupted() -> None:
    """A build the previous app process was running is lost; the next check starts it again."""
    with Session(db.get_engine()) as session:
        for p in session.exec(select(db.Project).where(db.Project.devcontainer_status == "building")).all():
            p.devcontainer_status, p.devcontainer_key = "", ""
            session.add(p)
        session.commit()
