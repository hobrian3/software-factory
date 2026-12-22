# Choose a working example

Start at the root of a [reviewed source checkout](../docs/getting-started.md#1-install-and-prepare-the-check-image)
with Git, an installed Factory CLI and local Docker. Examples come from source,
separately from the CLI installer. Keep private state outside the target.
Use the scripted paths below without model credentials.

| To learn how to… | Try | Look for |
| --- | --- | --- |
| Catch a wrong implementation | [Events](events/README.md) | Two failed cases, then a repair and matching replay |
| Prove a fix preserves another rule | [Span export](spans/README.md) | A passing control regresses on the first attempt |
| Check browser behavior and appearance | [Annotations](../docs/reference.md#browser-checks) | Selection and saved notes survive a refresh |

## Dependency and deployment examples

| To learn how to… | Try | Look for |
| --- | --- | --- |
| Diagnose a missing Python dependency | [Invoices](invoices/README.md) | The locked image passes where the generic image fails |
| Prepare packages before disconnecting | [Python and npm](managed/README.md) | Checks pass after the local registries stop |
| Test a built image as its deployed user | [Final image](../docs/final-image.md#run-the-synthetic-example) | A cache permission error missed by development checks |

## For Factory contributors

[Self-development](../benchmarks/self/README.md) uses three scripted tasks on a historical
checkout. The [shared Python image builder](../scripts/build-python-image.sh) supplies
test tools for multiple workflows.

Keep acceptance inputs and scripted proposals outside each sample target.
A `fixtures/` folder beside a task supplies the numbered proposals that make
`--demo` reproducible. Test-only controls belong under `tests/`.
Keep the repository, private state and matching images for [replay](../docs/architecture.md#replay).
