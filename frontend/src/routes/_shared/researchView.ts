import { requestJson } from './api';
import { objectiveWorkItem, type ObjectiveWorkItem } from './researchWorkItems';

export type ObjectiveSummary = {
	work_item: ObjectiveWorkItem | null;
	objective_id: string;
	rank: number;
	question: string;
	material_scope: string[];
	variables: string[];
	outcomes: string[];
	requested_comparator: string | null;
	seed_document_ids: string[];
	origin: 'system_discovered' | 'chat_assisted';
	confirmation_status: 'candidate' | 'confirmed';
	active_analysis_version: number | null;
	published_analysis_version: number | null;
};

export type ObjectiveList = {
	workspace_id: string;
	objectives: ObjectiveSummary[];
	offset?: number;
	limit?: number | null;
	total?: number;
};

export type ObjectiveDetail = ObjectiveSummary & {
	workspace_id: string;
	mechanisms: string[];
	constraints: string[];
	excluded_document_ids: string[];
	confidence: number;
	reason: string | null;
	source_relationship_ids: string[];
	parent_objective_id: string | null;
	parent_analysis_version: number | null;
	derivation_basis: Array<Record<string, unknown>>;
	created_at: string | null;
	updated_at: string | null;
};

export type ObjectiveScopeDecision = {
	document_id: string;
	classification: 'likely_relevant' | 'needs_inspection' | 'confidently_out_of_scope';
	reason: string;
	doc_role: string;
	map_status: string;
	matched_support_refs: string[];
	is_seed: boolean;
};

export type ObjectiveScope = {
	workspace_id: string;
	objective_id: string;
	counts: {
		likely_relevant: number;
		needs_inspection: number;
		confidently_out_of_scope: number;
	};
	recommended_document_ids: string[];
	review_document_ids: string[];
	excluded_document_ids: string[];
	decisions: ObjectiveScopeDecision[];
};

export type ObjectiveScientificAttribute = {
	name: string;
	value: string | number | boolean;
	unit: string | null;
};

export type ExperimentSource = {
	document_id: string;
	source_fingerprint: string;
	source_digest?: string;
	source_kind: string;
	source_ref: string;
	quote: string;
};

export type ExperimentMeasurement = {
	measurement_key: string;
	outcome: string;
	variant_key: string | null;
	test_key: string | null;
	value: unknown;
	unit: string | null;
	result_text: string | null;
	statistics: Record<string, unknown>;
	result_kind: string;
	binding_status: string;
	source_refs: ExperimentSource[];
};

export type ExperimentComparison = {
	comparison_key: string;
	baseline_variant_key: string;
	target_variant_key: string;
	outcome: string;
	baseline_measurement_keys: string[];
	target_measurement_keys: string[];
	changed_variables: Array<{
		name: string;
		baseline_value: unknown;
		target_value: unknown;
		unit: string | null;
	}>;
	matched_conditions: ObjectiveScientificAttribute[];
	basis: string;
	direction: string;
	reported_statement: string | null;
	status: string;
	relation_status: string;
	reasons: string[];
	source_refs: ExperimentSource[];
};

export type PaperExperimentRevision = {
	experiment_id: string;
	experiment_version: number;
	document_id: string;
	label: string;
	scope_description: string;
	variants: Array<{
		variant_key: string;
		variant_label: string;
		subject_attributes: ObjectiveScientificAttribute[];
		intervention_attributes: ObjectiveScientificAttribute[];
		state: ObjectiveScientificAttribute[];
	}>;
	test_conditions: Array<{
		test_key: string;
		test_type: string;
		parameters: ObjectiveScientificAttribute[];
		missing_parameters: string[];
	}>;
	measurements: ExperimentMeasurement[];
	comparisons: ExperimentComparison[];
};

export type ExperimentSelection = {
	selection_id: string;
	experiment_id: string;
	experiment_version: number;
	outcome: string;
	measurement_keys: string[];
	comparison_keys: string[];
	missing_context: string[];
};

export type ComparisonGroup = {
	group_id: string;
	outcome: string;
	comparison_basis: string[];
	status: 'comparable' | 'conditional' | 'insufficient';
	limitations: string[];
	members: Array<{
		selection_id: string;
		role: string;
		comparability: string;
		reason: string;
	}>;
};

export type ExperimentFinding = {
	workspace_id: string;
	objective_id: string;
	analysis_version: number;
	finding_id: string;
	statement: string;
	factors: string[];
	outcome: string;
	direction: string;
	assertion_strength: string;
	attribution_scope: string;
	synthesis_status: string;
	certainty: number | null;
	display_rank: number;
	mechanisms: Array<{
		source_term: string;
		relation_type: string;
		target_term: string;
		direction: string;
		assertion_strength: string;
	}>;
	scientific_context: Record<
		string,
		Array<{ name: string; value: string | number | boolean; unit: string | null }>
	>;
	limitations: string[];
	selection_ids: string[];
	comparison_group_ids: string[];
	origin: string;
	parent_finding_id: string | null;
};

export type EvidenceCoverage = {
	document_id: string;
	status: 'selected' | 'excluded' | 'incomplete';
	reason: string;
	experiments: { experiment_id: string; experiment_version: number }[];
	screening_note: string | null;
	source_refs: ExperimentSource[];
	observations: {
		statement: string;
		limitations: string[];
		result_kind: string;
		source_refs: ExperimentSource[];
	}[];
};

export type EvidenceGap = {
	gap_id: string;
	document_ids: string[];
	missing_evidence: string;
	why_it_matters: string;
	resolution_criteria: string;
};

export type LegacyEvidenceRecord = {
	evidence_id: string;
	document_id: string | null;
	evidence_role: string | null;
	selection_status: string | null;
	source_excerpt: string | null;
	source_refs: ExperimentSource[];
	record: Record<string, unknown>;
};

export type ExperimentAnalysisProjection = {
	status?: 'succeeded';
	phase?: 'published' | 'abstained' | 'historical' | 'completed';
	disposition?:
		| 'conclusion'
		| 'coverage_incomplete'
		| 'insufficient_evidence'
		| 'insufficient_confirmation';
	reasons?: string[];
	coverage?: EvidenceCoverage[];
	gaps?: EvidenceGap[];
	workspace_id: string;
	objective_id: string;
	analysis_version: number;
	projection_version:
		| 'objective-evidence.v2'
		| 'paper-experiment-analysis.v1'
		| 'legacy-objective-analysis.v1';
	selections: ExperimentSelection[];
	comparison_groups: ComparisonGroup[];
	experiments: PaperExperimentRevision[];
	findings: ExperimentFinding[];
	legacy_evidence?: LegacyEvidenceRecord[];
	source?: string;
	archive_digest?: string | null;
};

export async function fetchWorkspaceObjectives(
	workspaceId: string,
	signal?: AbortSignal
): Promise<ObjectiveList> {
	let items: unknown;
	const data = (await requestJson(
		'/workspaces/' + encodeURIComponent(workspaceId) + '/objectives',
		{ signal },
		(meta) => {
			items = meta?.objective_work_items;
		}
	)) as ObjectiveList;
	if (data.workspace_id !== workspaceId || !Array.isArray(data.objectives)) {
		throw new Error('Objective list response does not match workspace_id.');
	}
	for (const objective of data.objectives)
		objective.work_item = objectiveWorkItem(items, objective.objective_id);
	return data;
}

export async function fetchObjectiveDetail(
	workspaceId: string,
	objectiveId: string,
	signal?: AbortSignal
): Promise<ObjectiveDetail> {
	const path =
		'/workspaces/' +
		encodeURIComponent(workspaceId) +
		'/objectives/' +
		encodeURIComponent(objectiveId);
	let items: unknown;
	const data = (await requestJson(path, { signal }, (meta) => {
		items = meta?.objective_work_items;
	})) as ObjectiveDetail;
	if (data.workspace_id !== workspaceId || data.objective_id !== objectiveId) {
		throw new Error('Objective detail response does not match the requested resource.');
	}
	data.work_item = objectiveWorkItem(items, objectiveId);
	return data;
}

export async function fetchObjectiveScope(
	workspaceId: string,
	objectiveId: string
): Promise<ObjectiveScope> {
	const path =
		'/workspaces/' +
		encodeURIComponent(workspaceId) +
		'/objectives/' +
		encodeURIComponent(objectiveId) +
		'/scope';
	const data = (await requestJson(path)) as ObjectiveScope;
	if (data.workspace_id !== workspaceId || data.objective_id !== objectiveId) {
		throw new Error('Objective scope response does not match the requested resource.');
	}
	return data;
}

export function experimentAnalysisExportUrl(
	workspaceId: string,
	objectiveId: string,
	analysisVersion: number,
	format: 'json' | 'csv'
) {
	const params = new URLSearchParams({ analysis_version: String(analysisVersion), format });
	return (
		'/workspaces/' +
		encodeURIComponent(workspaceId) +
		'/objectives/' +
		encodeURIComponent(objectiveId) +
		'/experiment-analysis/export?' +
		params
	);
}

function validReview(data: ExperimentAnalysisProjection) {
	const text = (s: unknown) => typeof s === 'string' && !!s.trim();
	const texts = (values: unknown) =>
		Array.isArray(values) && values.length > 0 && values.every(text);
	const sources = (refs: ExperimentSource[], doc: string) =>
		Array.isArray(refs) &&
		refs.length > 0 &&
		refs.every(
			(s) =>
				s?.document_id === doc &&
				[s.source_kind, s.source_ref, s.source_fingerprint, s.source_digest, s.quote].every(text)
		);
	const { coverage, gaps, reasons, disposition, phase } = data;
	if (
		data.status !== 'succeeded' ||
		!texts(reasons) ||
		!Array.isArray(coverage) ||
		!coverage.length ||
		!Array.isArray(gaps) ||
		!coverage.every(
			(c) =>
				text(c?.document_id) &&
				text(c.reason) &&
				['selected', 'excluded', 'incomplete'].includes(c.status) &&
				sources(c.source_refs, c.document_id) &&
				Array.isArray(c.experiments) &&
				c.experiments.every(
					(r) =>
						text(r?.experiment_id) &&
						Number.isSafeInteger(r.experiment_version) &&
						r.experiment_version > 0
				) &&
				(c.experiments.length ? c.screening_note === null : text(c.screening_note)) &&
				Array.isArray(c.observations) &&
				c.observations.every(
					(n) =>
						text(n?.statement) &&
						text(n.result_kind) &&
						texts(n.limitations) &&
						sources(n.source_refs, c.document_id) &&
						n.source_refs.every((ref) =>
							c.source_refs.some(
								(source) =>
									source.source_ref === ref.source_ref &&
									source.source_kind === ref.source_kind &&
									source.source_fingerprint === ref.source_fingerprint &&
									source.source_digest === ref.source_digest &&
									source.quote === ref.quote
							)
						)
				)
		)
	)
		return false;
	const documents = new Set(coverage.map((c) => c.document_id));
	if (
		documents.size !== coverage.length ||
		new Set(gaps.map((g) => g?.gap_id)).size !== gaps.length ||
		!gaps.every(
			(g) =>
				text(g?.gap_id) &&
				texts(g.document_ids) &&
				new Set(g.document_ids).size === g.document_ids.length &&
				g.document_ids.every((id: string) => documents.has(id)) &&
				[g.missing_evidence, g.why_it_matters, g.resolution_criteria].every(text)
		)
	)
		return false;
	const selected = new Set<string>();
	for (const s of data.selections) {
		const revision = data.experiments.find(
			(r) => r.experiment_id === s.experiment_id && r.experiment_version === s.experiment_version
		);
		if (
			!revision ||
			!coverage.some(
				(c) =>
					c.document_id === revision.document_id &&
					c.experiments.some(
						(r) =>
							r.experiment_id === s.experiment_id && r.experiment_version === s.experiment_version
					)
			)
		)
			return false;
		selected.add(revision.document_id);
	}
	if (coverage.some((c) => (c.status === 'selected') !== selected.has(c.document_id))) return false;
	if (phase === 'published')
		return (
			disposition === 'conclusion' &&
			!!data.findings.length &&
			!!data.selections.length &&
			!gaps.length
		);
	if (phase !== 'abstained' || data.findings.length) return false;
	if (disposition === 'insufficient_confirmation') return !!data.selections.length && !gaps.length;
	if (data.selections.length || data.comparison_groups.length) return false;
	return coverage.some((c) => c.status === 'incomplete')
		? disposition === 'coverage_incomplete' && !gaps.length
		: disposition === 'insufficient_evidence' && !!gaps.length;
}

export async function fetchExperimentAnalysis(
	workspaceId: string,
	objectiveId: string,
	analysisVersion: number
): Promise<ExperimentAnalysisProjection> {
	const path =
		'/workspaces/' +
		encodeURIComponent(workspaceId) +
		'/objectives/' +
		encodeURIComponent(objectiveId) +
		'/experiment-analysis';
	const data = (await requestJson(
		path + '?analysis_version=' + encodeURIComponent(String(analysisVersion))
	)) as ExperimentAnalysisProjection;
	const validProjection =
		data.projection_version === 'legacy-objective-analysis.v1'
			? data.status === 'succeeded' &&
				(data.phase === 'historical' || data.phase === 'completed') &&
				Array.isArray(data.legacy_evidence) &&
				data.legacy_evidence.every(
					(item) => typeof item?.evidence_id === 'string' && Array.isArray(item.source_refs)
				) &&
				data.selections?.length === 0 &&
				data.comparison_groups?.length === 0 &&
				data.experiments?.length === 0 &&
				data.disposition === undefined &&
				data.coverage === undefined &&
				data.gaps === undefined &&
				data.reasons === undefined
			: data.projection_version === 'objective-evidence.v2'
				? validReview(data)
				: data.projection_version === 'paper-experiment-analysis.v1' &&
					data.phase === undefined &&
					data.reasons === undefined &&
					data.coverage === undefined &&
					data.disposition === undefined &&
					data.gaps === undefined;
	if (
		data.workspace_id !== workspaceId ||
		data.objective_id !== objectiveId ||
		!Number.isSafeInteger(analysisVersion) ||
		analysisVersion < 1 ||
		data.analysis_version !== analysisVersion ||
		![data.selections, data.experiments, data.comparison_groups, data.findings].every(
			Array.isArray
		) ||
		!validProjection
	) {
		throw new Error('Experiment analysis response does not match the requested analysis.');
	}
	return data;
}
