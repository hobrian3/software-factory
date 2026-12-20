"""Machine-local dependency policy and locked, credential-free installation."""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import tomllib
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urldefrag, urljoin

from . import base_images, registry, updates
from .artifacts import Preparation, write
from .base_images import BASE, inspect_base
from .models import Model
from .registry import RegistryError, endpoint, fetch
from .workspace import safe_file

LABEL = "software-factory.dependencies"


class Trust(Model):
    ca_bundle: str | None = None
    use_https_proxy: bool = False


class Python(Model):
    index: str
    artifact_prefixes: list[str] = []
    token_file: str | None = None


class Npm(Model):
    registry: str
    scopes: dict[str, str] = {}
    token_file: str | None = None
    scope_tokens: dict[str, str] = {}


class Docker(Model):
    base_images: dict[str, str] | None = None


class Operator(Model):
    docker: Docker = Docker()
    trust: Trust = Trust()
    python: Python | None = None
    npm: Npm | None = None


def private_file(path, repo, label):
    p = Path(path)
    try:
        if (
            not p.is_absolute()
            or p.is_relative_to(repo)
            or p.resolve().is_relative_to(repo)
            or not p.is_file()
            or not 0 < p.stat().st_size <= 4_000_000
        ):
            raise ValueError
        return p.read_bytes()
    except (ValueError, OSError):
        raise RegistryError(f"Missing, unreadable or unsafe {label}") from None


def operator(path, repo):
    try:
        profile = Operator.model_validate(
            tomllib.loads(
                private_file(path.absolute(), repo, "operator profile").decode()
            )
        )
        return profile, base_images.mappings(profile.docker.base_images)
    except RegistryError:
        raise
    except (OSError, ValueError, RuntimeError):
        raise RegistryError(
            "Invalid operator settings. Check duplicate keys and [docker.base_images]"
        ) from None


def settings(path, repo):
    try:
        profile, mapping = operator(path, repo)
        ca = (
            private_file(profile.trust.ca_bundle, repo, "CA bundle")
            if profile.trust.ca_bundle is not None
            else b""
        )
        if len(ca) > 500 * 1024:
            raise RegistryError("CA bundle exceeds the BuildKit 500 KiB secret limit")
        registry.trust(ca)
        proxy = (
            os.environ.get("HTTPS_PROXY", "") if profile.trust.use_https_proxy else ""
        )
        if profile.trust.use_https_proxy and not proxy:
            raise RegistryError("Missing HTTPS_PROXY")
        sources = {}
        if p := profile.python:
            sources["python"] = (p.index, p.token_file)
        if n := profile.npm:
            sources["npm"] = (n.registry, n.token_file)
            if n.scope_tokens.keys() - n.scopes.keys():
                raise RegistryError("Unknown npm token scope")
            for scope, url in n.scopes.items():
                if not re.fullmatch(r"@[a-z0-9][a-z0-9._-]*", scope):
                    raise RegistryError("Invalid npm scope")
                sources[scope] = (url, n.scope_tokens.get(scope))
        if not sources:
            raise RegistryError("No operator registries configured")
        result = {}
        for name, (url, file) in sources.items():
            url = url.rstrip("/") + "/"
            endpoint(url)
            token = (
                private_file(file, repo, "registry token file").decode("ascii").strip()
                if file is not None
                else ""
            )
            if file and not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", token):
                raise RegistryError("Invalid registry token")
            result[name] = (url, token)
            if name == "python" and profile.python.artifact_prefixes:
                root = url.removesuffix("simple/")
                if not url.endswith("/simple/") or endpoint(root).path in (
                    "/",
                    "/repository/",
                ):
                    raise RegistryError(
                        "Artifact prefixes require a repository-specific /simple/ index"
                    )
                for prefix in profile.python.artifact_prefixes:
                    endpoint(prefix)
                    if (
                        not prefix.startswith(root)
                        or prefix == root
                        or not prefix.endswith("/")
                    ):
                        raise RegistryError(
                            "Expected a wheel directory inside the approved repository"
                        )
                result[name] = (url, token, *profile.python.artifact_prefixes)
        return result, ca, proxy, mapping
    except RegistryError:
        raise
    except (OSError, ValueError, RuntimeError):
        raise RegistryError("Invalid operator settings") from None


def reject_override(data, kind):
    if isinstance(data, dict):
        if "artifact_prefixes" in data:
            raise RegistryError(
                "Set artifact_prefixes only in the private operator profile"
            )
        if "base_images" in data or "docker" in data:
            raise RegistryError(
                f"Set {BASE[kind]} only in the private operator profile"
            )
        for value in data.values():
            reject_override(value, kind)
    elif isinstance(data, list):
        for value in data:
            reject_override(value, kind)


def project_files(repo, cwd, kind):
    config = safe_file(repo, ".factory/config.toml")
    if config.is_file():
        reject_override(tomllib.loads(config.read_text()), kind)

    root = repo / cwd
    if root.resolve() != root or not root.is_relative_to(repo) or not root.is_dir():
        raise RegistryError("Expected a project directory inside the repository")
    # Inspect parent settings as well, but never pass them to a package manager.
    for directory in (root, *root.parents):
        for name in (
            ".npmrc",
            ".yarnrc",
            ".yarnrc.yml",
            "pip.conf",
            "pip.ini",
            "uv.toml",
            ".pypirc",
        ):
            if (directory / name).exists() or (directory / name).is_symlink():
                raise RegistryError(
                    "Conflicting project registry or trust configuration"
                )
        if (directory / "pyproject.toml").exists():
            tool = tomllib.loads(
                safe_file(directory, "pyproject.toml").read_text()
            ).get("tool", {})
            reject_override(tool.get("software_factory", {}), kind)
            if set(tool.get("uv", {})) & {
                "index",
                "index-url",
                "extra-index-url",
                "sources",
                "find-links",
                "allow-insecure-host",
                "native-tls",
                "system-certs",
            } or "source" in tool.get("poetry", {}):
                raise RegistryError("Conflicting Python package source")
        if kind == "npm":
            if any(
                (directory / n).exists()
                for n in ("yarn.lock", "pnpm-lock.yaml", "pnpm-workspace.yaml")
            ):
                raise RegistryError("Yarn and pnpm layouts are unsupported")
            if (directory / "package.json").exists():
                package = json.loads(safe_file(directory, "package.json").read_bytes())
                if (
                    "workspaces" in package
                    or package.get("packageManager", "npm").split("@")[0] != "npm"
                ):
                    raise RegistryError("Unsupported workspace or package manager")
                if (
                    "publishConfig" in package
                    or "registry" in package
                    or "config" in package
                ):
                    raise RegistryError("Conflicting npm project configuration")
        if directory == repo:
            break
    if kind == "npm":
        locks = [
            n
            for n in ("package-lock.json", "npm-shrinkwrap.json")
            if (root / n).exists()
        ]
        if len(locks) != 1:
            raise RegistryError(
                "Provide exactly one package-lock.json or npm-shrinkwrap.json"
            )
        names = ["package.json", *locks]
    else:
        names = ["requirements.lock"]
        names.extend(
            n
            for n in (
                "pyproject.toml",
                "requirements.in",
                "requirements.txt",
                "uv.lock",
            )
            if (root / n).exists()
        )
    files = {}
    for name in names:
        path = safe_file(root, name)
        if not path.is_file() or path.stat().st_size > 8_000_000:
            raise RegistryError(f"Missing or oversized {name}")
        files[name] = path.read_bytes()
    return files


def fingerprint(files, base=None):
    if base:
        files = {**files, "docker.base": json.dumps(base, sort_keys=True).encode()}
    return hashlib.sha256(
        b"".join(
            name.encode() + b"\0" + hashlib.sha256(raw).digest()
            for name, raw in files.items()
        )
    ).hexdigest()


def npm_plan(files, sources):
    from .harness.requirements import unique_object

    package, lock = [
        json.loads(raw, object_pairs_hook=unique_object) for raw in files.values()
    ]
    entries = lock.get("packages", {})
    if lock.get("lockfileVersion") not in (2, 3) or "" not in entries:
        raise RegistryError("Use a consistent npm lockfile version 2 or 3")
    groups = (
        "dependencies",
        "devDependencies",
        "optionalDependencies",
        "peerDependencies",
    )
    for group in groups:
        if package.get(group, {}) != entries[""].get(group, {}):
            raise RegistryError(
                "Stale npm lockfile. Regenerate and review it before preparation"
            )
    required = set(package.get("dependencies", {})) - set(
        package.get("optionalDependencies", {})
    )
    required.update(package.get("devDependencies", {}))
    peers = package.get("peerDependenciesMeta", {})
    required.update(
        name
        for name in package.get("peerDependencies", {})
        if peers.get(name, {}).get("optional") is not True
    )
    for name in required:
        entry = entries.get("node_modules/" + name)
        if not isinstance(entry, dict) or not all(
            isinstance(entry.get(key), str) and entry[key].strip()
            for key in ("version", "resolved", "integrity")
        ):
            raise RegistryError(
                "Incomplete npm lockfile. Each required direct dependency needs a "
                "node_modules entry with version, resolved and integrity. "
                "Regenerate and review the lockfile before preparation"
            )
    if "overrides" in package or "workspaces" in entries[""]:
        raise RegistryError("Unsupported npm overrides or workspace")
    plan = []
    for path, entry in entries.items():
        for group in groups:
            for value in entry.get(group, {}).values():
                if not re.fullmatch(r"[a-zA-Z0-9.*+~^<>=| -]+", value):
                    raise RegistryError("Unsupported npm dependency source")
        if not path:
            continue
        match = re.fullmatch(
            r"(?:node_modules/(?:@[a-z0-9._-]+/)?[a-z0-9._-]+/)*node_modules/(?:(@[a-z0-9._-]+)/)?([a-z0-9._-]+)",
            path,
        )
        if not match or entry.get("link") or entry.get("inBundle"):
            raise RegistryError("Unsupported npm source or workspace link")
        scope = match[1]
        name = (scope + "/" if scope else "") + match[2]
        if entry.get("name", name) != name:
            raise RegistryError("Unsupported npm package alias")
        base, token = sources.get(scope, sources["npm"])
        url = entry.get("resolved", "")
        endpoint(url)
        if not url.startswith(base + name + "/-/") or not url.endswith(".tgz"):
            raise RegistryError("Unapproved npm lockfile origin or package path")
        sri = entry.get("integrity", "")
        if not re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", sri):
            raise RegistryError("Require SHA-512 integrity for all npm tarballs")
        plan.append((base, url, token, sri))
    # npm v2 also carries a legacy dependency tree. Never silently ignore a
    # conflicting source there, even though npm ci will run offline.
    approved = {url for _, url, _, _ in plan}
    pending = list(lock.get("dependencies", {}).values())
    while pending:
        dep = pending.pop()
        if dep.get("resolved") not in approved:
            raise RegistryError("Conflicting npm legacy lockfile source")
        pending.extend(dep.get("dependencies", {}).values())
    return plan


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a" and (url := dict(attrs).get("href")):
            self.links.append(url)


def python_plan(raw):
    plan = []
    for line in raw.decode().replace("\\\n", " ").splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        match = re.fullmatch(
            r"([A-Za-z0-9][A-Za-z0-9_.-]*)==([a-zA-Z0-9.+!_-]+)(?:\s+--hash=sha256:[a-f0-9]{64})+",
            line,
        )
        if not match:
            raise RegistryError(
                "Use requirements.lock with exact versions and SHA-256 hashes, wheels only"
            )
        plan.append(
            (
                re.sub("[-_.]+", "-", match[1]).lower(),
                match[2],
                re.findall(r"sha256:([a-f0-9]{64})", line),
            )
        )
    if not plan:
        raise RegistryError("Empty requirements.lock")
    return plan


def wheels(raw, stage, source, ca, proxy, *, attempt=None):
    base, token, *directories = source
    plan = python_plan(raw)
    if attempt is not None:
        attempt.stage = "wheel_download"
    for name, version, hashes in plan:
        url = base + name + "/"
        index = Links()
        index.feed(fetch(base, url, ca, proxy, token).decode())
        found = False
        for link in index.links:
            path, fragment = urldefrag(urljoin(url, link))
            filename = path.rsplit("/", 1)[-1]
            if not filename.lower().startswith(
                name.replace("-", "_") + "-" + version.lower() + "-"
            ) or not filename.endswith(".whl"):
                continue
            if fragment.startswith("sha256=") and fragment[7:] not in hashes:
                continue
            approved = next(
                (p for p in (base, *directories) if path.startswith(p)), None
            )
            if not approved:
                raise RegistryError(
                    "Unapproved registry origin or path. Check python.artifact_prefixes",
                    reason="artifact_path_not_approved",
                )
            content = fetch(approved, path, ca, proxy, token)
            if hashlib.sha256(content).hexdigest() not in hashes:
                raise RegistryError("Wheel SHA-256 mismatch", reason="hash_mismatch")
            (stage / filename).write_bytes(content)
            found = True
        if not found:
            raise RegistryError("Locked wheel unavailable from approved index")


def build(tmp, base, recipe, secrets, *, image=None):
    context = tmp / "context"
    context.mkdir(exist_ok=True)
    args = [
        "docker",
        "build",
        "--progress=plain",
        "--pull=false",
        "--no-cache",
        "--network=" + ("host" if "probe" in secrets else "none"),
    ]
    env = {"PATH": os.environ["PATH"], "DOCKER_BUILDKIT": "1"}
    if base.evidence:
        # Keep the Docker context and credential helper, without implicit build proxies.
        for key in (
            "HOME",
            "DOCKER_CONFIG",
            "DOCKER_CONTEXT",
            "DOCKER_HOST",
            "DOCKER_TLS_VERIFY",
            "DOCKER_CERT_PATH",
        ):
            if key in os.environ:
                env[key] = os.environ[key]
        args += ["--platform", base.evidence["platform"], "--provenance=false"]
        for name in ("http_proxy", "https_proxy", "ftp_proxy", "all_proxy", "no_proxy"):
            for key in (name, name.upper()):
                args += ["--build-arg", key + "="]
    else:
        env.update(HOME=str(tmp), DOCKER_CONFIG=str(tmp / "docker"))
    if image:
        if base.evidence:
            args.append("--load")
        args += ["-t", image]
    mounts = []
    for name, raw in secrets.items():
        path = tmp / name
        path.write_bytes(raw)
        args += ["--secret", f"id={name},src={path}"]
        mounts.append(f"--mount=type=secret,id={name},required=true")
    dockerfile = f"FROM {base.reference}\n" + recipe.replace("MOUNTS", " ".join(mounts))
    try:
        result = subprocess.run(
            [*args, "-f", "-", str(context)],
            cwd=tmp,
            env=env,
            input=dockerfile.encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=180 if image else 30,
        )
    except (OSError, subprocess.SubprocessError):
        raise RegistryError(
            f"BuildKit unavailable for {base.name}. Check the active builder"
        ) from None
    if result.returncode:
        raw = result.stdout.lower()
        if any(
            msg in raw for msg in (b"x509:", b"tls handshake", b"certificate verify")
        ):
            reason = "check builder TLS trust"
        elif any(
            msg in raw
            for msg in (b"unauthorized", b"denied", b"401 ", b"403 ", b"forbidden")
        ):
            reason = "check Docker registry authorization"
        elif (
            b"failed to resolve" in raw
            or b"load metadata" in raw
            and b"process " not in raw
        ):
            reason = "check builder access to the pinned base and platform"
        else:
            reason = "check the pinned base, runtime and lock compatibility"
        raise RegistryError(f"BuildKit failed for {base.name}: {reason}")
    return result.stdout


def diagnose(path, repo, connect, kinds=None):
    sources, ca, proxy, mapping = settings(path, repo)
    needed = set(sources).intersection(BASE) if kinds is None else set(kinds)
    active = connect and not offline()
    names = [k for k in sources if k in needed or k.startswith("@") and "npm" in needed]
    if active:
        needed.add("python")  # The package TLS probe runs registry.py.
    refs = {k: base_images.resolve(k, mapping) for k in BASE if k in needed}
    expected = base_images.platform() if mapping is not None else None
    urls = [sources[name][0] for name in names]
    result = {
        "trust": "PEM" if ca else "system",
        "docker_pull": "untested",
        "base_images": {},
        "bases": {},
        "host": ["untested"] * len(names),
        "build_container": ["untested"] * len(names),
        "offline": offline(),
    }
    bases = {}
    for kind, ref in refs.items():
        status = result["bases"][kind] = dict(
            logical=BASE[kind],
            mapped=mapping is not None,
            platform=expected or "engine default",
            digest="unverified",
            builder="untested",
        )
        try:
            base = inspect_base(kind, ref, expected)
            bases[kind] = base
            result["base_images"][kind] = "cached"
            status["digest"] = (
                "verified" if mapping is not None else "repository digest"
            )
            if mapping is not None:
                status["approval"] = base.evidence["approval"]
        except RegistryError as exc:
            result["base_images"][kind] = "missing"
            status["error"] = str(exc)
        if kinds and kind in kinds and kind not in sources:
            status["error"] = f"Configure the approved {kind} package registry"
    if active and not any("error" in s for s in result["bases"].values()):
        result["host"] = registry.probe_all(urls, ca, proxy)
        for kind, base in bases.items():
            if kind == "npm" and mapping is None:
                continue
            status = result["bases"][kind]
            try:
                with TemporaryDirectory() as tmp:
                    if kind == "python":
                        output = build(
                            Path(tmp),
                            base,
                            "RUN MOUNTS python -I /run/secrets/client\n",
                            {
                                "probe": json.dumps([urls, proxy]).encode(),
                                "ca": ca,
                                "client": Path(registry.__file__).read_bytes(),
                            },
                        )
                        result["build_container"] = json.loads(
                            re.search(rb"FACTORY_PROBE=(\[.*?\])", output)[1]
                        )
                    else:
                        build(Path(tmp), base, "RUN node --version\n", {})
                    status["builder"] = "available"
            except (
                RegistryError,
                subprocess.SubprocessError,
                OSError,
                TypeError,
                ValueError,
            ) as exc:
                status["builder"] = "failed"
                status["error"] = (
                    str(exc)
                    if isinstance(exc, RegistryError)
                    else "Build probe unavailable"
                )
                if kind == "python":
                    result["build_container"] = ["build probe unavailable"] * len(names)
    for key in ("host", "build_container"):
        safe_names = [
            name if not name.startswith("@") else f"scope-{i}"
            for i, name in enumerate(names)
        ]
        result[key] = dict(zip(safe_names, result[key], strict=True))
    return result


def offline():
    return updates.offline() or any(
        updates.enabled(name)
        for name in ("PIP_NO_INDEX", "NPM_CONFIG_OFFLINE", "npm_config_offline")
    )


def prepare(path, repo, cwd, tool, image, *, attempt=None):
    attempt = attempt or Preparation()
    attempt.stage = "operator"
    if offline():
        raise RegistryError(
            "Offline mode. Load a previously prepared image", reason="offline"
        )
    if not re.fullmatch(r"factory-deps:[a-z0-9][a-z0-9._-]{0,95}", image):
        raise RegistryError("Use a local factory-deps:NAME image")
    sources, ca, proxy, mapping = settings(path, repo)
    kind = "npm" if tool == "npm" else "python"
    if kind not in sources:
        raise RegistryError(f"Missing approved registry for {kind}")
    if mapping is not None:
        base_images.state_dir(repo)
    attempt.stage = "project"
    files = project_files(repo, cwd, kind)
    attempt.stage = "base_image"
    base = inspect_base(kind, base_images.resolve(kind, mapping))
    with TemporaryDirectory() as folder:
        tmp = Path(folder)
        secrets = {"ca": ca}
        stage = tmp / "context"
        stage.mkdir()
        if kind == "npm":
            attempt.stage = "lock"
            plan = npm_plan(files, sources)
            config = ["strict-ssl=true", "registry=" + sources["npm"][0]]
            config.extend(
                f"{k}:registry={v[0]}" for k, v in sources.items() if k.startswith("@")
            )
            if ca:
                config.append("cafile=/run/secrets/ca")
            for name, raw in files.items():
                (stage / name).write_bytes(raw)
            secrets["npmrc"] = ("\n".join(config) + "\n").encode()
            attempt.stage = "tarball_download"
            for i, (origin, url, token, sri) in enumerate(plan):
                data = fetch(origin, url, ca, proxy, token)
                if base64.b64encode(hashlib.sha512(data).digest()).decode() != sri[7:]:
                    raise RegistryError("npm SHA-512 mismatch", reason="hash_mismatch")
                (stage / f"pkg{i}.tgz").write_bytes(data)
            command = """export npm_config_userconfig=/run/secrets/npmrc npm_config_offline=true npm_config_ignore_scripts=true
cp /stage/*.json .
for tarball in /stage/*.tgz; do
  [ ! -f "$tarball" ] || npm cache add --ignore-scripts --offline "$tarball"
done
npm ci --ignore-scripts --no-audit --no-fund --offline
mkdir -p /opt/factory/node_modules
if [ -d node_modules ]; then
  rm -f node_modules/.package-lock.json
  cp -a node_modules/. /opt/factory/node_modules/
fi
node --version > /opt/factory/tools
npm --version >> /opt/factory/tools"""
        else:
            attempt.stage = "installer"
            if tool == "uv":
                executable = shutil.which("uv")
                if not executable or Path(executable).resolve().is_relative_to(repo):
                    raise RegistryError("Missing uv executable")
                shutil.copyfile(executable, stage / "uv")
            attempt.stage = "lock"
            wheels(
                files["requirements.lock"],
                stage,
                sources["python"],
                ca,
                proxy,
                attempt=attempt,
            )
            (stage / "lock").write_bytes(files["requirements.lock"])
            secrets["index"] = sources["python"][0].encode()
            flags = "--no-index --find-links=/stage --require-hashes --only-binary=:all: --target=/opt/factory -r /stage/lock"
            if tool == "pip":
                command = "export PIP_CONFIG_FILE=/dev/null PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_INDEX_URL=$(cat /run/secrets/index)\n"
                if ca:
                    command += "export PIP_CERT=/run/secrets/ca\n"
                command += (
                    "python -m pip install "
                    + flags
                    + "\npython -m pip --version > /opt/factory/tools"
                )
            else:
                command = "cp /stage/uv /tmp/uv; chmod 700 /tmp/uv\nexport UV_DEFAULT_INDEX=$(cat /run/secrets/index)\n"
                command += (
                    "export SSL_CERT_FILE=/run/secrets/ca\n"
                    if ca
                    else "export UV_SYSTEM_CERTS=true\n"
                )
                command += (
                    "/tmp/uv pip install --offline --no-config "
                    + flags
                    + "\n/tmp/uv --version > /opt/factory/tools"
                )
        evidence = base.evidence
        if evidence:
            check = (
                "python -I -c 'import sys; assert sys.version_info[:2] == (3, 12)'"
                if kind == "python"
                else """node -e 'process.exit(process.versions.node.split(".")[0] === "22" ? 0 : 1)'"""
            )
            command = check + "\n" + command
        digest = fingerprint(files, evidence)
        label = f"{kind}:mapped:{digest}" if evidence else f"{kind}:{digest}"
        recipe = f"""RUN MOUNTS --mount=type=bind,target=/stage --mount=type=tmpfs,target=/tmp <<'INSTALL'
set -eu
export HOME=/tmp/home
mkdir -p "$HOME" /tmp/project
cd /tmp/project
# Keep package-manager output out of the builder history.
exec >/dev/null 2>&1
{command}
INSTALL
LABEL {LABEL}={label}
"""
        if kind == "python":
            recipe += "ENV PYTHONPATH=/opt/factory PYTHONDONTWRITEBYTECODE=1 PATH=/opt/factory/bin:$PATH HOME=/tmp\n"
        attempt.stage = "build"
        build(tmp, base, recipe, secrets, image=image)
    attempt.stage = "receipt"
    receipt = metadata(image, kind, files, base=base)
    versions = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--entrypoint",
            "cat",
            receipt["image_id"],
            "/opt/factory/tools",
        ],
        stderr=subprocess.DEVNULL,
        timeout=15,
        text=True,
    )
    numbers = re.findall(r"(?m)^(?:v|uv |pip )?(\d+\.\d+\.\d+)", versions)
    if len(numbers) != (2 if kind == "npm" else 1):
        raise RegistryError("Missing installer version in prepared image")
    receipt["tools"] = (
        {"node": numbers[0], "npm": numbers[1]} if kind == "npm" else {tool: numbers[0]}
    )
    if kind == "npm":
        receipt["lifecycle"] = (
            "Skipped install scripts. Packages that require them are unsupported."
        )
    if evidence:
        record = base_images.receipt_path(repo, receipt["image_id"])
        record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write(
            record,
            dict(
                profile=str(path.absolute()),
                base=evidence,
                image_id=receipt["image_id"],
            ),
        )
    return receipt


def metadata(image, kind, files, *, base=None, replay=False, approved=None, root=None):
    try:
        info = base_images.inspect_image(image)
        identity = info["Id"]
        if image.startswith("sha256:") and image != identity:
            raise RegistryError("Prepared image ID mismatch")
        actual = info["Os"] + "/" + info["Architecture"]
        label = (info["Config"].get("Labels") or {}).get(LABEL, "")
        result = dict(
            inputs_sha256=fingerprint(files), image_id=identity, platform=actual
        )
        if label.startswith(kind + ":mapped:"):
            if base:
                evidence = base.evidence
                if tuple(info["RootFS"]["Layers"][: len(base.layers)]) != base.layers:
                    raise RegistryError(
                        "Prepared image does not match the inspected base layers"
                    )
            else:
                record = json.loads(
                    base_images.receipt_path(root, identity).read_bytes()
                )
                if record["image_id"] != identity:
                    raise RegistryError("Prepared image evidence ID mismatch")
                evidence = record["base"]
                profile = Path(record["profile"])
                if not replay and approved is None and profile.exists():
                    _, mapping = operator(profile, root)
                    approved = base_images.approval(base_images.resolve(kind, mapping))
            if approved is not None and evidence["approval"] != approved:
                raise RegistryError(
                    f"Approved {BASE[kind]} pin changed. Run factory prepare again"
                )
            if (
                evidence["logical"] != BASE[kind]
                or evidence["platform"] != actual
                or actual != base_images.platform()
            ):
                raise RegistryError(
                    f"Wrong platform for {BASE[kind]}. Run factory prepare again"
                )
            expected = kind + ":mapped:" + fingerprint(files, evidence)
            result["base"] = evidence
        else:
            if approved or base and base.evidence:
                raise RegistryError(
                    f"Missing mapped {BASE[kind]} evidence. Run factory prepare again"
                )
            expected = kind + ":" + result["inputs_sha256"]
        if label != expected:
            raise RegistryError("Dependency inputs changed. Run factory prepare again")
        return result
    except RegistryError:
        raise
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
    ):
        raise RegistryError(
            "Missing prepared image or base evidence. Run factory prepare or load the pinned image and evidence"
        ) from None


def validate(root, spec, *, replay=False, bases=None):
    prepared = {}
    for job in spec.commands:
        if not job.dependencies:
            continue
        try:
            files = project_files(root, job.cwd, job.dependencies)
            if job.dependencies == "npm":
                scripts = json.loads(files["package.json"]).get("scripts", {})
                script = scripts.get(job.command[2])
                if not isinstance(script, str) or not script.strip():
                    raise RegistryError("Missing declared npm script")
            prepared[job.name] = metadata(
                job.image,
                job.dependencies,
                files,
                replay=replay,
                root=root,
                approved=(bases or {}).get(job.dependencies, {}).get("approval"),
            )
        except RegistryError:
            raise
        except (OSError, ValueError, AttributeError, TypeError, KeyError):
            raise RegistryError(
                "Invalid dependency inputs. Run factory prepare again"
            ) from None
    return prepared


def command(job):
    if job.dependencies != "npm":
        return job.command
    return [
        "sh",
        "-ec",
        """mkdir -p /tmp/work
cp -R . /tmp/work
cd /tmp/work
rm -rf node_modules
ln -s /opt/factory/node_modules node_modules
exec npm --offline --ignore-scripts --no-audit --no-fund run "$1"
""",
        "npm",
        job.command[2],
    ]
