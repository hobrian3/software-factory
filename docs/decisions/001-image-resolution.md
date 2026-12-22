# 001 · Resolve a shared image once per invocation

Proposed for v0.16.0. Independent review pending.

## Problem and justification

Four jobs shared an image. The released resolver ran four engine probes and
four image inspections before it could start work.

## Current architecture

```mermaid
flowchart TD
  A[Each job] --> B[Engine capability check]
  B --> C[Image inspection]
  C --> D[Validate job identity]
```

## Proposed architecture

```mermaid
flowchart TD
  A[Each job] --> B{Resolved in this call?}
  B -->|No| C[Probe and inspect]
  C --> D[Remember successful identity]
  B -->|Yes| E[Validate job identity]
  D --> E
```

## Alternatives

Keeping the existing loop repeats work. A process-wide cache could miss
engine changes. Reuse the existing resolver with a local dictionary.

## Dependencies

The harness configuration module calls the verification engine. Neither
provider selection nor GitHub authorization belongs in this lookup.

## Invariants

Prefer the saved image ID over a tag. Check every job. Propagate failures.
Probe again on the next invocation. Keep Docker isolation and acceptance intact.

## Verification

Run `tests/test_harness.py::test_per_resolution_image_identity`. On Linux with
Docker 29.9.1 and a cached v0.15.1 self image, one warm-up and ten measured
four-job resolutions gave median 389 ms before (350–406 ms) and 103 ms after
(92–118 ms). Metadata calls fell from eight to two. This sample ran outside
the regression suite against the same cached image.

## Compatibility and rollback

No state migration. Revert the call-local lookup to per-job inspection.
Existing pins and verification records remain required.

## Limitations

This measures lookup latency only. Delivery throughput and other platforms
remain unverified. All references in one resolution use the same local engine.
