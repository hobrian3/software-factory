# Release procedure

Each minor release delivers a named engineering capability. Use patch versions for compatible fixes. Never infer publication dates or create historical tags from package metadata alone.

1. Freeze scope. Set `[project].version` in `pyproject.toml`, run `uv lock`, and update the changelog and affected guides. Copy the [notes template](template.md) to `.github/releases/vX.Y.Z.md`. Match the changelog heading exactly.
2. From a clean release checkout, run the checks below. Review archive members, credentials, dependency changes and installation from the resulting wheel. Preserve the original installation if replay needs it.
   Before tagging a major or designated release, [prepare the approved example image](../../docs/development.md#prepare-the-optional-documentation-examples) from the reviewed build. Run `factory maintenance release "$tag" --revision HEAD --examples --json` with the matching CLI. Obtain [independent review](../../docs/maintenance.md#prepare-a-release) of the exact diff and findings. Record outstanding evidence separately.
3. With authorization, submit the reviewed changes for CI. Require green **Factory CI** on the pull request and on the exact merged main commit. Record its SHA. Never tag uncommitted work or move an existing tag.
4. After tag approval, use the commands below with the verified main SHA. **Prepare release** calls the same verification job, checks the tag and package metadata, audits the standard distributions, verifies each native offline archive, and collects all four distributions and SHA256SUMS in the final workflow artifact. It has read-only repository permissions.
5. Verify the downloaded checksums and release notes. In a separate copy of the notes, replace the pending verification paragraph with links to both successful runs. After publication approval, create the GitHub release against the existing tag. This procedure does not publish to a package registry.

## Local validation

```sh
uv sync --locked
tag=$(uv run --offline python -c 'import tomllib; print("v" + tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
uv run --offline python scripts/release.py "$tag"
uv run --offline ruff check .
uv run --offline ruff format --check .
# Prepare Docker images as described in AGENTS.md before running the suite.
uv run --offline pytest
uv build
uv run --offline python scripts/release.py "$tag" dist
(cd dist && sha256sum -c SHA256SUMS)
```

Local `uv build` distributions have no default workflow pin. Use an explicit
reviewed `--factorylight-sha` for development. Only **Prepare release** uses
`scripts/release.py "$GITHUB_REF_NAME" dist --tagged`. It checks the repository,
tag push, checkout and commit, then stages `software_factory/release-pin.txt`
outside the checkout. The wheel and source audits require the exact release tag
and reviewed commit. The native jobs repeat that check with `--tagged` and test
the installed pin after a clean installation and upgrade. Do not substitute a
local build for a published artifact. Verify the downloaded checksums before use.

## Native offline archives

Keep the standard audit above separate. It rejects any unexpected file in dist.
Use a clean dist directory containing the two audited standard distributions and
their SHA256SUMS on each runner. The builder requires CPython 3.12, uv and approved
access to the locked wheels and build-only pip. It consumes the audited wheel
and a hashed runtime export of uv.lock. It fails when no compatible binary wheel
or license is present. The archive is separate from the standard source distribution.

On a clean Linux x86_64 checkout after local validation, put the verified previous
stable wheel in a separate directory and set `previous` to its absolute path.

```sh
uv run --locked --no-dev python scripts/offline.py "$tag" linux-amd64
uv run --offline --no-dev python scripts/release.py "$tag" dist --offline
(cd dist && sha256sum -c SHA256SUMS)
docker run --rm --network none --user 1000:1000 -e HOME=/tmp \
  -v "$PWD/dist:/dist:ro" -v "$previous:/old:ro" \
  -v "$(command -v uv):/usr/local/bin/uv:ro" \
  -v "$PWD/scripts/verify_offline.py:/verify.py:ro" \
  python:3.12-slim python -I /verify.py /dist /old
sh scripts/verify_upgrade.sh "$previous"
```

The native audit checks the three local distribution digests, archive paths, executable installer, exact audited wheel, compatible wheel tags, locked runtime graph and license files. Only after both jobs pass does the collection job combine the two native archives with the original distributions and recheck all four hashes.

The Apple Silicon job uses `macos-arm64` and runs the same installer tests under
a network-denying macOS sandbox. Both jobs exercise an empty cache, failure
recovery, skill links, custom files, CLI startup and rollback. Linux additionally
replays an actual scripted run after upgrade. When adding a target, update
`distribution.TARGETS`, add its native runner and network isolation step, and verify
the supported interpreter and wheel tags. Do not publish intermediate artifacts.

## Recover a native job that never started

Both platforms remain mandatory. A failed matrix job does not cancel its sibling.
If GitHub reports a runner shortage, check the affected job's annotations.
Confirm that no runner started, no steps ran and the other required jobs passed.
Use the job database ID from the same tag run, not a job number from a URL.

```sh
gh run view "$release_run" --json headBranch,headSha,workflowName,jobs \
  --jq '{tag:.headBranch,sha:.headSha,name:.workflowName,jobs:[.jobs[]|{name,databaseId,conclusion,steps:(.steps|length)}]}'
```

Confirm **Prepare release**, the existing tag and its reviewed SHA.
After approval, retry only the affected job and its dependents:

```sh
gh run rerun --job "${job_id:?set the verified job database ID}"
```

Resume the download checks below only after both native jobs and collection pass.
Collection requires each native manifest to match the same audited wheel and source.
If capacity remains unavailable, wait for a runner. If a step failed or an artifact
expired, stop and investigate. Never move the tag or combine files from different runs.

## Remote gates

Run each action only after direct operator approval for that action.
Confirm `hobrian3/factorylight`, the target and exact reviewed revision before each approval.
A tag creation approval does not authorize a tag push or release publication.
Stop if the scope or revision changes. These instructions grant no approval.
Keep the same shell and set `sha` to the reviewed main commit, `ci_run` to its successful main run ID and `release_run` to the subsequent tag run ID.

```sh
git fetch origin main
test "$(git rev-parse origin/main)" = "$sha" &&
test "$(git rev-parse HEAD)" = "$sha" &&
test "$(gh run view "$ci_run" --json headSha,conclusion,headBranch,workflowName --jq '[.headSha,.conclusion,.headBranch,.workflowName] | join(" ")')" = "$sha success main Factory CI" &&
git tag "$tag" "$sha"
```

After separate tag-push approval, confirm the existing tag still names the reviewed commit.

```sh
test "$(git rev-parse "$tag^{commit}")" = "$sha" &&
git push origin "refs/tags/$tag"
```

```sh
gh run watch "$release_run" --exit-status &&
test "$(gh run view "$release_run" --json headSha,workflowName --jq '[.headSha,.workflowName] | join(" ")')" = "$sha Prepare release" &&
assets=$(mktemp -d) &&
gh run download "$release_run" -n "software-factory-$tag" -D "$assets" &&
(cd "$assets" && sha256sum -c SHA256SUMS) &&
cp ".github/releases/$tag.md" "$assets/notes.md"
```

Edit and review the copied notes before publication.

```sh
gh release create "$tag" --verify-tag \
  --title "$(head -n 1 "$assets/notes.md" | cut -c 3-)" \
  --notes-file "$assets/notes.md" \
  "$assets"/*.whl "$assets"/*.tar.gz "$assets/SHA256SUMS"
```
