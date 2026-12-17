# Roadmap

1. **Local delivery (current).** One task, one committed repository, structured proposals, external JSON acceptance checks and review artifacts. Keep the offline repair scenario green.
2. **Broader verification.** Add new protocols when a real service or pipeline requires them. Use the same acceptance suite to compare Pi and OpenHands adapters. Require isolation tests before enabling agent shell access.
3. **Task decomposition.** Introduce explicit dependencies and human approval when requirements span independently reviewable changes. Preserve a report per task.
4. **Cross-repository delivery.** Track base revisions and compatibility checks across repositories. Add opt-in pull request creation with separate, narrowly scoped credentials.
5. **Shared execution.** Measure queueing and resource pressure before introducing workers. Establish stronger isolation, retention policies and cost controls before sharing infrastructure across users.

Automatic merges and deployments remain outside the delivery workflow.
