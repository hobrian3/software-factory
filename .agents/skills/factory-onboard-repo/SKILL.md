---
name: factory-onboard-repo
description: "Assess a new target repository for the software factory. Use before its first run to discover build and test commands, verify compatibility with the installed harness and propose one small pilot."
---

# Assess a new factory target

1. Resolve the trusted CLI checkout and target Git root separately. Record HEAD, local changes, applicable AGENTS.md, entry points, dependency locks and CI. Generation sees committed files. Local verification includes working-tree edits. Keep the assessment read-only.
2. Run `factory onboard --repo "$TARGET_REPO"`. Review metadata, environment names, dependency files and CI hints. Presets are suggestions. Only use `--write` when explicitly asked to create a project configuration. Trace a synthetic input through the public interface. Confirm the available options with `factory run --help`. Review suggested npm commands and versioned capabilities. For legacy profiles, each `execute(data)` starts a fresh container in `/app`. It gets JSON on stdin and must exit zero with one JSON value across combined stdout and stderr. No network, installation step or writable source tree is available.
3. Check that a trusted local image contains the dependencies. Use a disposable, restricted container for a baseline probe. For a text CLI, a trusted in-container driver may return the exit code and captured streams as JSON. Keep assertions in external pytest. Never import the target on the host.
4. Distinguish commands inspected from commands run. Return **Ready for a pilot**, **Needs setup** or **Needs verifier support**, with evidence, one bounded task and a regression case. Do not submit work here.
