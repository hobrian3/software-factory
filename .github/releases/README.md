# Release procedure

Each minor release delivers a named engineering capability. Use patch versions for compatible fixes. Never infer publication dates or create historical tags from package metadata alone.

1. Freeze scope. Set `[project].version` in `pyproject.toml`, run `uv lock`, and update the changelog, roadmap and affected guides. Copy the [notes template](template.md) to `.github/releases/vX.Y.Z.md`. Match the changelog heading exactly.
2. From a clean release checkout, run the checks below. Review archive members, credentials, dependency changes and installation from the resulting wheel. Preserve the original installation if replay needs it.
3. With authorization, submit the reviewed changes for CI. Require green **Factory CI** on the pull request and on the exact merged main commit. Record its SHA. Never tag uncommitted work or move an existing tag.
4. After tag approval, use the commands below with the verified main SHA. **Prepare release** calls the same verification job, checks the tag and package metadata, builds both distributions and uploads the checked files as a workflow artifact. It has read-only repository permissions.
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

## Remote gates

Run each block only with the relevant authorization. Keep the same shell and set `sha` to the reviewed main commit, `ci_run` to its successful main run ID and `release_run` to the subsequent tag run ID.

```sh
git fetch origin main
test "$(git rev-parse origin/main)" = "$sha" &&
test "$(git rev-parse HEAD)" = "$sha" &&
test "$(gh run view "$ci_run" --json headSha,conclusion,headBranch,workflowName --jq '[.headSha,.conclusion,.headBranch,.workflowName] | join(" ")')" = "$sha success main Factory CI" &&
git tag "$tag" "$sha" &&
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
