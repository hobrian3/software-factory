"""Disposable HTTPS package registries and a tiny mixed project. No external packages."""

import base64
import hashlib
import io
import json
import ssl
import subprocess
import tarfile
import tempfile
import threading
import uuid
import zipfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def wheel():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("example_dep.py", "VALUE = 42\n")
        metadata = "example_dep-1.0.dist-info/"
        archive.writestr(
            metadata + "METADATA",
            "Metadata-Version: 2.1\nName: example-dep\nVersion: 1.0\n",
        )
        archive.writestr(
            metadata + "WHEEL",
            "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        archive.writestr(
            metadata + "RECORD",
            "".join(
                f"{name},,\n" for name in archive.namelist() + [metadata + "RECORD"]
            ),
        )
    return stream.getvalue()


def tarball(name):
    stream = io.BytesIO()
    package = dict(
        name=name, version="1.0.0", scripts={"install": "touch RAN_INSTALL && exit 1"}
    )
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for file, src in [
            ("package.json", json.dumps(package)),
            ("index.js", "module.exports = 21"),
        ]:
            entry = tarfile.TarInfo("package/" + file)
            entry.size = len(src)
            archive.addfile(entry, io.BytesIO(src.encode()))
    return stream.getvalue()


def certificate(folder):
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=Synthetic-Test-Only",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-keyout",
            "key",
            "-out",
            "ca.pem",
        ],
        cwd=folder,
        stderr=subprocess.DEVNULL,
        check=True,
    )


@contextmanager
def example(folder, *, nexus=False):
    certificate(folder)
    data = wheel()
    filename = "example_dep-1.0-py3-none-any.whl"
    content = {
        "/simple/example-dep/": f'<a href="{filename}">wheel</a>'.encode(),
        "/simple/example-dep/" + filename: data,
    }
    if nexus:
        content = {
            "/repository/python/simple/example-dep/": f'<a href="../../packages/demo/{filename}">wheel</a>'.encode(),
            "/repository/python/packages/demo/" + filename: data,
        }
    tokens = {
        key: "TEST_ONLY_" + uuid.uuid4().hex for key in ("simple", "public", "team")
    }
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            section = self.path.split("/")[1]
            if nexus and section == "repository":
                section = "simple"
            if self.path == "/redirect/" or self.path.startswith(
                "/repository/python/packages/redirect/"
            ):
                self.send_response(302)
                self.send_header("Location", "/forbidden/")
            elif self.path in ("/simple/", "/public/", "/team/"):
                self.send_response(200)
            elif self.headers.get("Authorization") != "Bearer " + tokens.get(
                section, ""
            ):
                self.send_response(403)
            elif self.path in content:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(content[self.path])
                return
            else:
                self.send_response(404)
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(folder / "ca.pem", folder / "key")
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        base = f"https://127.0.0.1:{server.server_port}"
        for section, value in tokens.items():
            (folder / section).write_text(value)
        profile = folder / "operator.toml"
        profile.write_text(f"""[trust]
ca_bundle = "{folder}/ca.pem"
[python]
index = "{base}{"/repository/python" if nexus else ""}/simple/"
token_file = "{folder}/simple"
[npm]
registry = "{base}/public/"
token_file = "{folder}/public"
[npm.scopes]
"@demo" = "{base}/team/"
[npm.scope_tokens]
"@demo" = "{folder}/team"
""")
        repo = folder / "target"
        backend = repo / "backend"
        frontend = repo / "frontend"
        settings = repo / ".factory"
        for d in (backend, frontend, settings):
            d.mkdir(parents=True)
        (backend / "requirements.lock").write_text(
            "example-dep==1.0 --hash=sha256:" + hashlib.sha256(data).hexdigest() + "\n"
        )
        (backend / "check.py").write_text(
            "from example_dep import VALUE\nassert VALUE == 42\n"
        )
        deps = {"one": "1.0.0", "@demo/two": "1.0.0"}
        package = dict(
            name="demo",
            version="1.0.0",
            dependencies=deps,
            scripts={"test": "node test.js", "build": "node build.js"},
        )
        (frontend / "package.json").write_text(json.dumps(package))
        (frontend / "test.js").write_text(
            "const assert=require('node:assert'); assert.equal(require('one')+require('@demo/two'),42); assert.deepEqual(Object.keys(require('node:os').networkInterfaces()),['lo']);\n"
        )
        (frontend / "build.js").write_text(
            "require('node:fs').writeFileSync('output.txt','built');\n"
        )
        packages = {"": {"dependencies": deps}}
        for section, name in zip(("public", "team"), deps, strict=True):
            path = f"/{section}/{name}/-/pkg.tgz"
            content[path] = tarball(name)
            packages["node_modules/" + name] = dict(
                version="1.0.0",
                resolved=base + path,
                integrity="sha512-"
                + base64.b64encode(hashlib.sha512(content[path]).digest()).decode(),
                hasInstallScript=True,
            )
        (frontend / "package-lock.json").write_text(
            json.dumps(dict(lockfileVersion=3, packages=packages))
        )
        suffix = uuid.uuid4().hex[:10]
        config = 'version = 1\n[harness]\ncapabilities = ["commands"]\n'
        for name, kind, cwd, cmd in [
            ("service", "python", "backend", ["python", "check.py"]),
            ("unit", "npm", "frontend", ["npm", "run", "test"]),
            ("assets", "npm", "frontend", ["npm", "run", "build"]),
        ]:
            config += f"""
[[harness.commands]]
name = "{name}"
dependencies = "{kind}"
cwd = "{cwd}"
image = "factory-deps:{kind}-{suffix}"
command = {json.dumps(cmd)}
"""
        (settings / "config.toml").write_text(config)
        for args in (
            ["init", "-q"],
            ["add", "."],
            [
                "-c",
                "user.name=Example",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-qm",
                "baseline",
            ],
        ):
            subprocess.run(["git", *args], cwd=repo, check=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield repo, profile, suffix, requests
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    folder = Path(tempfile.mkdtemp())
    with example(folder) as (repo, profile, suffix, _):
        for tool, cwd, kind in [
            ("pip", "backend", "python"),
            ("npm", "frontend", "npm"),
        ]:
            subprocess.run(
                [
                    "factory",
                    "prepare",
                    "--repo",
                    repo,
                    "--operator",
                    profile,
                    "--tool",
                    tool,
                    "--project",
                    cwd,
                    "--image",
                    f"factory-deps:{kind}-{suffix}",
                ],
                check=True,
            )
        subprocess.run(
            ["factory", "doctor", "--repo", repo, "--operator", profile, "--connect"],
            check=True,
        )
    print(f"Registries stopped. Target {repo}", flush=True)
    subprocess.run(
        ["factory", "verify", "--repo", repo, "--out", folder / "state"], check=True
    )
