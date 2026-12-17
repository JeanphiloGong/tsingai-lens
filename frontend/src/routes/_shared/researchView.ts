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

export type ExperimentAnalysisProjection = {
	workspace_id: string;
	objective_id: string;
	analysis_version: number;
	projection_version: string;
	selections: ExperimentSelection[];
	comparison_groups: ComparisonGroup[];
	experiments: PaperExperimentRevision[];
	findings: ExperimentFinding[];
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
	if (
		data.workspace_id !== workspaceId ||
		data.objective_id !== objectiveId ||
		data.analysis_version !== analysisVersion
	) {
		throw new Error('Experiment analysis response does not match the requested analysis.');
	}
	return data;
}
