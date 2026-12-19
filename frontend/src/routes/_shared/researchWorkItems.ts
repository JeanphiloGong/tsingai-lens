import { requestJson } from './api';
import { readTaskEvents, type TaskExecutionEvent } from '$lib/agent/api';

export type DocumentPreparationState = {
	workspace_id: string;
	document_id: string;
	status: string;
	current_stage: string | null;
	progress_percent: number;
	progress_detail: Record<string, unknown>;
	errors: string[];
	warnings: string[];
	preparation_fingerprint: string | null;
	input_fingerprint: string | null;
	started_at: string | null;
	finished_at: string | null;
};

export type ResearchWorkItemScope = {
	work_item_id: string;
	workspace_id: string;
	title: string;
	kind: string;
	status: string;
	current_stage: string;
	document_ids: string[];
	revision: number;
};

export type ResearchWorkItemDetail = ResearchWorkItemScope & {
	timeline_id: string | null;
	objective_id: string | null;
	parent_work_item_id: string | null;
	input_revision_ids: string[];
	output_revision_ids: string[];
	task_ids: string[];
	requires_user_confirmation: boolean;
	blocked_reason: string | null;
};

export type ObjectiveWorkItem = Pick<
	ResearchWorkItemDetail,
	| 'work_item_id'
	| 'status'
	| 'current_stage'
	| 'revision'
	| 'requires_user_confirmation'
	| 'blocked_reason'
> & {
	analysis_version?: number | null;
	document_count: number;
	task_id: string | null;
	task_status: string | null;
	error_code: string | null;
};

export function objectiveWorkItem(
	metadata: unknown,
	objectiveId: string
): ObjectiveWorkItem | null {
	if (!metadata || typeof metadata !== 'object' || !Object.hasOwn(metadata, objectiveId))
		return null;
	const item = (metadata as Record<string, ObjectiveWorkItem>)[objectiveId];
	if (
		!item ||
		typeof item.work_item_id !== 'string' ||
		!item.work_item_id.trim() ||
		!Number.isSafeInteger(item.revision) ||
		item.revision < 0 ||
		(item.analysis_version != null &&
			(item.status !== 'completed' ||
				item.current_stage !== 'completed' ||
				!Number.isSafeInteger(item.analysis_version) ||
				item.analysis_version < 1)) ||
		!Number.isSafeInteger(item.document_count) ||
		item.document_count < 0 ||
		typeof item.current_stage !== 'string' ||
		typeof item.status !== 'string' ||
		!(item.blocked_reason === null || typeof item.blocked_reason === 'string') ||
		typeof item.requires_user_confirmation !== 'boolean' ||
		!(
			(item.task_id === null && item.task_status === null) ||
			(typeof item.task_id === 'string' &&
				item.task_id.trim() &&
				typeof item.task_status === 'string')
		)
	)
		return null;
	return item;
}

export function canRevalidateSelection(item: ObjectiveWorkItem) {
	return (
		item.status === 'active' &&
		item.current_stage === 'selecting_experiments' &&
		item.task_status === 'completed' &&
		!!item.task_id &&
		!!item.blocked_reason &&
		!item.requires_user_confirmation &&
		item.error_code !== 'needs_reconciliation'
	);
}

export function canRetryObjectiveStage(item: ObjectiveWorkItem) {
	if (item.error_code === 'needs_reconciliation' || !item.task_id) return false;
	return (
		item.task_status === 'failed' ||
		item.task_status === 'cancelled' ||
		(item.task_status === 'completed' && !!item.blocked_reason)
	);
}

export async function runObjectiveStage(
	item: ObjectiveWorkItem,
	signal: AbortSignal,
	onEvent: (event: TaskExecutionEvent) => void,
	mode: 'advance' | 'revalidate' | 'retry' = 'advance'
) {
	const revalidate = mode === 'revalidate';
	const retry = mode === 'retry';
	if (
		item.status !== 'active' ||
		item.requires_user_confirmation ||
		item.error_code === 'needs_reconciliation' ||
		(revalidate && !canRevalidateSelection(item)) ||
		(retry && !canRetryObjectiveStage(item)) ||
		(mode === 'advance' && !!item.blocked_reason)
	)
		throw new Error('error.requestFailed');
	const path = `/research-work-items/${encodeURIComponent(item.work_item_id)}/tasks`;
	let taskId = item.task_id;
	if (item.task_status !== 'accepted' && item.task_status !== 'running') {
		if (!retry && item.task_status !== null && item.task_status !== 'completed')
			throw new Error('error.requestFailed');
		const result = await requestJson(path, {
			method: 'POST',
			signal,
			body: JSON.stringify({
				expected_revision: item.revision,
				revalidate_task_id: revalidate ? taskId : undefined,
				retry_task_id: retry ? taskId : undefined
			})
		});
		if (typeof result?.task_id !== 'string' || !result.task_id.trim()) {
			throw new Error('error.requestFailed');
		}
		// Research validated the saved draft. Only the refreshed Objective can show the next stage.
		if (item.task_status === 'completed' && !retry) {
			if (result.status === 'completed' && result.task_id === taskId) return;
			throw new Error('error.requestFailed');
		}
		if (
			result.task_id === taskId ||
			(result.status !== 'accepted' && result.status !== 'running')
		) {
			throw new Error('error.requestFailed');
		}
		taskId = result.task_id;
	}
	if (!taskId) throw new Error('error.requestFailed');
	await readTaskEvents(
		`${path}/${encodeURIComponent(taskId)}/events?after_revision=0`,
		signal,
		(event) => {
			if (event.task_id === taskId && event.work_item_id === item.work_item_id) onEvent(event);
		}
	);
}

export async function prepareWorkspaceDocument(
	workspaceId: string,
	documentId: string
): Promise<DocumentPreparationState> {
	const data = (await requestJson(
		`/workspaces/${encodeURIComponent(workspaceId)}/documents/${encodeURIComponent(documentId)}/preparation`,
		{ method: 'POST' }
	)) as DocumentPreparationState;
	if (data.workspace_id !== workspaceId || data.document_id !== documentId) {
		throw new Error('Document preparation response does not match the requested document.');
	}
	return data;
}

export async function getDocumentPreparation(
	workspaceId: string,
	documentId: string
): Promise<DocumentPreparationState> {
	const data = (await requestJson(
		`/workspaces/${encodeURIComponent(workspaceId)}/documents/${encodeURIComponent(documentId)}/preparation`,
		{ method: 'GET' }
	)) as DocumentPreparationState;
	if (data.workspace_id !== workspaceId || data.document_id !== documentId) {
		throw new Error('Document preparation response does not match the requested document.');
	}
	return data;
}

export async function formWorkspaceResearchQuestions(
	workspaceId: string,
	documentIds: string[]
): Promise<ResearchWorkItemScope> {
	const data = (await requestJson(
		`/workspaces/${encodeURIComponent(workspaceId)}/objective-discovery`,
		{
			method: 'POST',
			body: JSON.stringify({ document_ids: documentIds })
		}
	)) as ResearchWorkItemScope;
	if (data.workspace_id !== workspaceId || !data.work_item_id) {
		throw new Error('Research Work Item response does not match the requested workspace.');
	}
	return data;
}

export async function getResearchWorkItem(workItemId: string): Promise<ResearchWorkItemDetail> {
	return (await requestJson(
		`/research-work-items/${encodeURIComponent(workItemId)}`,
		{ method: 'GET' }
	)) as ResearchWorkItemDetail;
}

export function isResearchWorkItemActive(item: ResearchWorkItemDetail | ResearchWorkItemScope | null) {
	return Boolean(
		item &&
		item.current_stage !== 'objectives_created' &&
		['queued', 'active', 'processing'].includes(item.status)
	);
}
