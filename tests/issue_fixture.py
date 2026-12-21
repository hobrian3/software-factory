def connection(nodes):
    return dict(nodes=nodes, totalCount=len(nodes), pageInfo=dict(hasNextPage=False))


def evidence(issue):
    return dict(
        data=dict(
            repository=dict(
                issue=dict(
                    id=issue["node_id"],
                    number=issue["number"],
                    state="OPEN",
                    title=issue["title"],
                    body=issue.get("body") or "",
                    lastEditedAt=None,
                    labels=connection(list(reversed(issue["labels"]))),
                    timelineItems=connection(
                        [
                            dict(
                                __typename="LabeledEvent",
                                id="application",
                                label=dict(name="factory"),
                                actor=dict(login="maintainer"),
                                createdAt="2026-01-01T00:00:02Z",
                            )
                        ]
                    ),
                )
            )
        )
    )
