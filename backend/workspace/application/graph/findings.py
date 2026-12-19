"""Project current Findings and the specific experiment records supporting them."""

from document.application.source_reading import (
    SourceLocator,
    SourceReadingError,
    SourceReadingService,
)
from research.application.results.experiment_query_service import (
    ExperimentAnalysisBundle,
    read_analysis_bundle,
)
from research.domain.finding import Finding
from research.domain.objective import ResearchObjective
from research.domain.paper_experiment import (
    ExperimentComparison,
    ExperimentMeasurementResult,
    SourceReference,
)
from research.domain.scientific_fact import ScientificAttribute
from research.repositories.objective_repository import ObjectiveRepo
from workspace.application.graph.nodes import (
    CitingNode,
    FindingNode,
    SourceNode,
    source_node_id,
    value_text,
)
from workspace.application.graph.projection import GraphNode, GraphProjection, node_id


def _parameter_name(attribute: ScientificAttribute) -> str:
    return f"{attribute.name} · {value_text(attribute.value, attribute.unit)}"


def _measurement_name(item: ExperimentMeasurementResult) -> str:
    value = item.result_text or value_text(item.value, item.unit)
    return f"{item.outcome} · {value}"


def _comparison_name(item: ExperimentComparison, labels: dict[str, str]) -> str:
    baseline = labels.get(item.baseline_variant_key, item.baseline_variant_key)
    target = labels.get(item.target_variant_key, item.target_variant_key)
    return f"{baseline} 与 {target} 的 {item.outcome} 对比"


async def read_cited_source_node(
    reader: SourceReadingService,
    workspace_id: str,
    reference: SourceReference,
    identifier: str,
) -> SourceNode:
    """Keep the cited location even when the current parse cannot resolve it."""
    kind = (
        "paragraph" if reference.source_kind == "text_window" else reference.source_kind
    )
    try:
        window = await reader.read_source(
            workspace_id=workspace_id,
            document_id=reference.document_id,
            source_kind=reference.source_kind,
            source_ref=reference.source_ref,
            source_version=reference.source_fingerprint,
            limit=160,
        )
    except SourceReadingError as exc:
        return SourceNode(
            identifier,
            kind,
            reference.source_ref,
            exc.code,
            source_version=reference.source_fingerprint,
            locator=SourceLocator(
                document_id=reference.document_id,
                source_kind=reference.source_kind,
                source_ref=reference.source_ref,
                source_type=(
                    "text"
                    if reference.source_kind == "text_window"
                    else reference.source_kind
                ),
                page=None,
                heading_path=None,
            ),
        )
    return SourceNode(
        identifier,
        kind,
        window.caption or window.content[:160] or reference.source_ref,
        source_version=window.source_version,
        locator=window.locator,
    )


async def add_published_findings(
    graph: GraphProjection,
    workspace_id: str,
    objectives: tuple[ResearchObjective, ...],
) -> None:
    """Only the Objective's publication, never the requested node, selects a snapshot."""
    reader = SourceReadingService()
    for objective in objectives:
        objective_id = objective.objective_id
        version = objective.published_analysis_version
        if version is None:
            continue
        analysis = await ObjectiveRepo.read_analysis(
            workspace_id, objective_id, version
        )
        if (
            analysis is None
            or analysis.status != "succeeded"
            or analysis.phase not in {"published", "completed"}
        ):
            continue
        if analysis.scientific_record_source == "legacy_snapshot":
            snapshot = await ObjectiveRepo.read_legacy_analysis(workspace_id, objective_id, version)
            if snapshot is not None and snapshot.status == "succeeded":
                for item in snapshot.payload.get("findings") or ():
                    if not isinstance(item, dict) or not item.get("finding_id") or not item.get("statement"):
                        continue
                    identifier = node_id("historical_finding", objective_id, version, item["finding_id"])
                    graph.nodes[identifier] = GraphNode(
                        identifier, "finding", item["statement"], "legacy_snapshot"
                    )
                    graph.connect(node_id("objective", objective_id), identifier, "has_finding")
            continue
        bundle = await read_analysis_bundle(workspace_id, objective_id, version)
        for finding in bundle.findings:
            await project_finding(graph, reader, workspace_id, bundle, finding)


async def project_finding(
    graph: GraphProjection,
    reader: SourceReadingService,
    workspace_id: str,
    bundle: ExperimentAnalysisBundle,
    finding: Finding,
) -> None:
    """Share graph nodes and edges while collecting support for just this Finding."""
    finding_node = node_id("finding", finding.finding_id)
    graph.connect(
        node_id("objective", finding.objective_id), finding_node, "has_finding"
    )
    nodes = graph.nodes
    evidence_edge_ids: set[str] = set()
    finding_citations: dict[SourceReference, SourceNode] = {}

    def connect_evidence(source: str, target: str, kind: str) -> None:
        evidence_edge_ids.add(graph.connect(source, target, kind))

    selected_ids = set(finding.selection_ids)
    for group in bundle.groups:
        if group.group_id in finding.comparison_group_ids:
            selected_ids.update(
                member.selection_id
                for member in group.members
                if member.role == "included"
            )

    revisions = {
        (
            stored.revision.experiment_id,
            stored.revision.experiment_version,
        ): stored.revision
        for stored in bundle.revisions
    }

    async def connect_sources(
        parent_id: str,
        refs: tuple[SourceReference, ...],
    ) -> tuple[tuple[SourceReference, SourceNode], ...]:
        citations: dict[SourceReference, SourceNode] = {}
        for reference in dict.fromkeys(refs):
            if (
                reference.source_kind not in {"text_window", "table", "figure"}
                or node_id("document", reference.document_id) not in nodes
            ):
                continue
            source_id = source_node_id(
                reference.document_id,
                reference.source_fingerprint,
                reference.source_kind,
                reference.source_ref,
            )
            target = nodes.get(source_id)
            if target is None:
                target = await read_cited_source_node(
                    reader, workspace_id, reference, source_id
                )
                nodes[source_id] = target
            assert isinstance(target, SourceNode)
            connect_evidence(parent_id, source_id, "supported_by")
            citations[reference] = target
        finding_citations.update(citations)
        return tuple(citations.items())

    for selection in bundle.selections:
        if selection.selection_id not in selected_ids:
            continue
        revision = revisions[(selection.experiment_id, selection.experiment_version)]
        paper_id = node_id("document", revision.document_id)
        if paper_id not in nodes:
            continue

        def experiment_node_id(kind: str, *keys: str) -> str:
            return node_id(
                kind, revision.experiment_id, revision.experiment_version, *keys
            )

        experiment_node = experiment_node_id("experiment")
        graph.connect(paper_id, experiment_node, "has_experiment")
        nodes.setdefault(
            experiment_node,
            GraphNode(
                experiment_node,
                "experiment",
                revision.label,
                revision.binding_status,
            ),
        )
        connect_evidence(finding_node, experiment_node, "uses_experiment")

        comparison_keys = set(selection.comparison_keys)
        comparisons = [
            item
            for item in revision.comparisons
            if item.comparison_key in comparison_keys
        ]
        # A Selection can name a comparison without listing its measurements separately.
        measurement_keys = set(selection.measurement_keys)
        variant_keys: set[str] = set()
        for comparison in comparisons:
            measurement_keys.update(comparison.baseline_measurement_keys)
            measurement_keys.update(comparison.target_measurement_keys)
            variant_keys.update(
                (comparison.baseline_variant_key, comparison.target_variant_key)
            )
        selected_measurements = [
            item
            for item in revision.measurements
            if item.measurement_key in measurement_keys
        ]
        variant_keys.update(
            item.variant_key
            for item in selected_measurements
            if item.variant_key is not None
        )
        test_keys = {item.test_key for item in selected_measurements}

        labels = {}
        for variant in revision.variants:
            if variant.variant_key not in variant_keys:
                continue
            labels[variant.variant_key] = variant.variant_label
            variant_node = experiment_node_id("variant", variant.variant_key)
            nodes[variant_node] = GraphNode(
                variant_node,
                "variant",
                variant.variant_label,
                variant.binding_status,
            )
            connect_evidence(experiment_node, variant_node, "has_variant")
            for attribute in (
                *variant.subject_attributes,
                *variant.intervention_attributes,
                *variant.state,
            ):
                parameter_node = experiment_node_id(
                    "parameter",
                    variant.variant_key,
                    attribute.name,
                    str(attribute.value),
                    attribute.unit or "",
                )
                nodes[parameter_node] = GraphNode(
                    parameter_node,
                    "parameter",
                    _parameter_name(attribute),
                    attribute.context_scope,
                )
                connect_evidence(variant_node, parameter_node, "has_parameter")

        for condition in revision.test_conditions:
            if condition.test_key not in test_keys:
                continue
            condition_node = experiment_node_id(
                "test_condition",
                condition.test_key,
            )
            nodes[condition_node] = GraphNode(
                condition_node,
                "test_condition",
                condition.method or condition.test_type,
                condition.binding_status,
            )
            connect_evidence(experiment_node, condition_node, "uses_test_condition")

        for measurement in selected_measurements:
            measurement_node = experiment_node_id(
                "measurement",
                measurement.measurement_key,
            )
            refs = (*measurement.source_refs, *measurement.binding_source_refs)
            nodes[measurement_node] = CitingNode(
                measurement_node,
                "measurement",
                _measurement_name(measurement),
                measurement.binding_status,
                citations=await connect_sources(measurement_node, refs),
            )
            parent = (
                experiment_node_id("variant", measurement.variant_key)
                if measurement.variant_key is not None
                else experiment_node
            )
            connect_evidence(parent, measurement_node, "has_measurement")
            if measurement.test_key is not None:
                connect_evidence(
                    measurement_node,
                    experiment_node_id("test_condition", measurement.test_key),
                    "uses_test_condition",
                )

        for comparison in comparisons:
            comparison_node = experiment_node_id(
                "comparison",
                comparison.comparison_key,
            )
            refs = (*comparison.source_refs, *comparison.binding_source_refs)
            nodes[comparison_node] = CitingNode(
                comparison_node,
                "comparison",
                _comparison_name(comparison, labels),
                comparison.status,
                citations=await connect_sources(comparison_node, refs),
            )
            connect_evidence(experiment_node, comparison_node, "has_comparison")
            for key in (
                *comparison.baseline_measurement_keys,
                *comparison.target_measurement_keys,
            ):
                connect_evidence(
                    comparison_node,
                    experiment_node_id("measurement", key),
                    "compares_measurement",
                )
            for variant_key in (
                comparison.baseline_variant_key,
                comparison.target_variant_key,
            ):
                connect_evidence(
                    comparison_node,
                    experiment_node_id("variant", variant_key),
                    "compares_variant",
                )

    nodes[finding_node] = FindingNode(
        finding_node,
        "finding",
        finding.statement,
        "published",
        finding=finding,
        evidence_edge_ids=tuple(sorted(evidence_edge_ids)),
        citations=tuple(finding_citations.items()),
    )
