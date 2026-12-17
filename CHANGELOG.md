# Changelog

Minor versions mark engineering capabilities. Patch versions cover compatible fixes. A milestone entry records scope, not publication. See [GitHub Releases](https://github.com/layer6ai-labs/software-factory/releases) for published assets.

## v0.3.0 — Portable Execution and Reproducible Verification

**Prepared for release.** [Release notes and upgrade guidance](.github/releases/v0.3.0.md)

### Added

- Replay a verified candidate against its archived criteria without calling a coding agent. Compare the original and replayed outcomes as JSON.
- Export lightweight or portable bundles. Include the exact Docker image on request for offline replay on compatible hosts.
- Check artifact digests and environment identities before verification. Run imported acceptance code separately from candidate containers.

### Changed

- Normal runs require a configured live agent. Replace `--agent mock` and implicit scripted runs with `--demo`.
- `factory metrics` groups results under `live`, `scripted`, `replay` and `unknown`. Update consumers of the former top-level rates.
- Older execution records remain inspectable. Replay requires a manifest and matching environment.

## v0.2.0 — Cross-Repository Developer Experience

**Historical milestone.** Package metadata and commits establish scope. No published release or tag was found.

- Added installable shared skills, Python project discovery, supplemental project checks and execution metrics.
- Added automated CI configuration and exercised the factory on an external Python project.

## v0.1.0 — Core Delivery Harness

**Historical milestone.** Package metadata and commits establish scope. No published release or tag was found.

- Introduced task submission, isolated Git workspaces, Codex generation, independent Docker checks and bounded repair.
- Added a resumable SQLite queue, structured run reports and reviewable patches.
