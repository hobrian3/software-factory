# Mixed Python and npm demonstration

From the trusted checkout with Factory on PATH, use Python 3.12, Git,
OpenSSL, Docker with BuildKit and the cached images below. Allow loopback
access for preparation and leave offline flags unset for that step. Skip
the pulls when both images are available locally.

```sh
docker pull python:3.12-slim
docker pull node:22-alpine
python3 examples/managed/demo.py
```

The script commits a disposable repository. It creates a temporary CA and three synthetic bearer tokens outside that repository. A loopback HTTPS server serves a Python wheel and two npm tarballs from separate paths. The scoped package uses its own token. Both npm install hooks would fail if executed. Doctor probes the host and build container. The server stops before the service, unit and build commands run.

Use the printed replay command, including its state directory. To repeat verification, set `target` to the printed target path.

```sh
FACTORY_OFFLINE=1 factory verify --repo "$target" --out "$(dirname "$target")/state"
```

Keep the two printed image names and temporary directory while reviewing replay. Remove those specific images and the temporary directory when finished. All data is synthetic. See the [operator guide](../../docs/managed-dependencies.md) before trying another repository.
