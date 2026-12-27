"""Read one trusted assessment. Do not rescan, infer approval or change replay data."""


def assessment(evidence: dict | None, *, design_proposal=None) -> dict:
    """The caller binds the verified attempt. Missing evidence never means passed."""
    report = evidence or {}
    architecture = report.get("architecture", {})
    interfaces = report.get("interfaces", [])
    paths = report.get("path_reviews", [])
    examples = report.get("examples", [])
    semantic = report.get("semantic", {})
    review = report.get("review", {})
    guides = set(report.get("guides", []))
    unresolved = []
    for row in interfaces + paths:
        if row.get("guide"):
            guides.add(row["guide"])
        if row["status"] in ("unverified", "update_required"):
            unresolved.append(row)
    for row in architecture.get("imports", []):
        unresolved.append(dict(row, reason="unmapped_dependency"))
    relationships = architecture.get("relationships", [])
    for row in relationships:
        if "update_required" in (row["diagram_status"], row["rationale_status"]):
            unresolved.append(dict(row, reason="relationship_documentation_drift"))
    if architecture.get("affected") or architecture.get("imports") or paths:
        unresolved.append(
            dict(
                reason="dynamic_and_cross_service_links_not_verified",
                sources=sorted(
                    set(architecture.get("affected", []))
                    | {row["source"] for row in architecture.get("imports", []) + paths}
                ),
            )
        )
    for row in examples:
        if row["status"] != "passed":
            unresolved.append(row)
    documentation = report.get("documentation", "unverified")
    if documentation == "unaffected":
        # An absent mapping cannot establish unchanged reader actions.
        documentation = "no_update_required" if interfaces else "unverified"
    if documentation == "update_required" or any(
        row["status"] == "update_required" for row in interfaces
    ):
        documentation = "update_required"
    elif paths or any(row["status"] == "unverified" for row in interfaces):
        documentation = "unverified"
    if documentation == "updated" and not any(
        row["status"] == "updated" and row["evidence"] for row in interfaces
    ):
        documentation = "unverified"
    status = report.get("status", "unverified")
    if status not in ("reported", "failed", "unverified"):
        status = "unverified"
    if status == "unverified":
        documentation = "unverified"
    return dict(
        status=status,
        documentation=documentation,
        reason=report.get("reason", ["missing_maintenance_assessment"]),
        guides=sorted(guides),
        decisions=architecture.get("decisions", []),
        diagrams=architecture.get("diagrams", []),
        relationships=relationships,
        examples=examples,
        interfaces=interfaces,
        unresolved=unresolved,
        rationale=dict(
            static=architecture.get("reason"),
            design_proposal=design_proposal,
            semantic=semantic.get("reason"),
        ),
        evidence=dict(
            static=dict(
                status=status,
                conformance=architecture.get("conformance", "unverified"),
                impact=architecture.get("impact", "unverified"),
            ),
            executed=[
                row
                for row in examples
                if row.get("image_id") and row["status"] in ("passed", "failed")
            ],
            reviewer=dict(
                status=report.get("review_status", "unverified"),
                verdict=review.get("verdict"),
                semantic=semantic.get("status", "unverified"),
            ),
        ),
        human_required=bool(semantic.get("human_required"))
        or bool(unresolved)
        or status != "reported"
        or documentation in ("update_required", "unverified")
        or review.get("verdict") not in (None, "passed")
        or bool(semantic and semantic.get("status") != "passed"),
    )
