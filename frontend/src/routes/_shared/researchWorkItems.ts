import { requestJson } from './api';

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
