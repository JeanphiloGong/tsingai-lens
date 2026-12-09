import { downloadBlob, requestJson } from './api';

export type SftCandidate = {
	candidate_id: string;
	task_id: string;
	output_id: string;
	task_family: string | null;
	completed_at: string;
	feedback: Array<Record<string, unknown>>;
	annotation: Record<string, unknown> | null;
	decision: Record<string, unknown> | null;
	split: string;
};

export type SftCandidatePage = {
	summary: SftSummary;
	items: SftCandidate[];
	total_count: number;
	offset: number;
	limit: number;
};

export type SftCandidateStatus = 'ready' | 'excluded' | 'failed';

export type SftExportFilters = {
	completed_from?: string;
	completed_to?: string;
	task_families?: string[];
	status?: SftCandidateStatus;
	candidate_ids?: string[];
};

export type SftCandidateFilters = Omit<SftExportFilters, 'candidate_ids'> & {
	sort?: 'oldest' | 'newest';
	offset?: number;
	limit?: number;
};

export type SftExport = {
	export_id: string;
	mode: string;
	status: 'queued' | 'running' | 'completed' | 'failed';
	row_count: number;
	digest: string | null;
	download_expires_at: string | null;
	error: string | null;
	dataset_contract: string;
};

export type SftExportPreview = {
	exportable_count: number;
	split_counts: Record<'train' | 'validation' | 'test', number>;
	estimated_bytes: number;
	dataset_contract: string;
};

export type SftSummary = {
	waiting_count: number;
	processed_count: number;
	failed_count: number;
	exportable_count: number;
};

export type SftCandidateDetail = SftCandidate & {
	processing_state: 'processed' | 'failed';
	messages: Array<{
		message_id: string;
		role: 'user' | 'assistant';
		content: string;
		created_at: string;
	}>;
	operations: Array<{
		operation_id: string;
		name: string;
		status: string;
		summary: string | null;
		safe_output: string | null;
		artifacts: Array<Record<string, unknown>>;
	}>;
	citations: Array<Record<string, unknown>>;
};

export async function listSftCandidates(
	filters: SftCandidateFilters = {}
): Promise<SftCandidatePage> {
	const params = new URLSearchParams({
		offset: String(filters.offset ?? 0),
		limit: String(filters.limit ?? 25)
	});
	if (filters.completed_from) params.set('completed_from', filters.completed_from);
	if (filters.completed_to) params.set('completed_to', filters.completed_to);
	for (const taskFamily of filters.task_families ?? []) params.append('task_families', taskFamily);
	if (filters.status) params.set('status', filters.status);
	if (filters.sort) params.set('sort', filters.sort);
	return requestJson(`/sft/candidates?${params.toString()}`) as Promise<SftCandidatePage>;
}

export async function readSftCandidate(candidateId: string): Promise<SftCandidateDetail> {
	return requestJson(
		`/sft/candidates/${encodeURIComponent(candidateId)}`
	) as Promise<SftCandidateDetail>;
}

export async function readSftExportPreview(filters: SftExportFilters): Promise<SftExportPreview> {
	const params = new URLSearchParams();
	if (filters.completed_from) params.set('completed_from', filters.completed_from);
	if (filters.completed_to) params.set('completed_to', filters.completed_to);
	for (const family of filters.task_families ?? []) params.append('task_families', family);
	if (filters.status) params.set('status', filters.status);
	for (const id of filters.candidate_ids ?? []) params.append('candidate_ids', id);
	const query = params.toString();
	return requestJson(
		'/sft/exports/preview' + (query ? '?' + query : '')
	) as Promise<SftExportPreview>;
}

export async function createSftExport(filters: SftExportFilters): Promise<SftExport> {
	return requestJson('/sft/exports', {
		method: 'POST',
		body: JSON.stringify(filters)
	}) as Promise<SftExport>;
}

export async function readSftExport(exportId: string): Promise<SftExport> {
	return requestJson(`/sft/exports/${encodeURIComponent(exportId)}`) as Promise<SftExport>;
}

export async function createAndWaitForSftExport(
	filters: SftExportFilters,
	onUpdate: (value: SftExport) => void
): Promise<SftExport> {
	let current = await createSftExport(filters);
	onUpdate(current);
	while (current.status === 'queued' || current.status === 'running') {
		await new Promise((resolve) => setTimeout(resolve, 500));
		current = await readSftExport(current.export_id);
		onUpdate(current);
	}
	return current;
}

export function downloadSftExport(exportId: string) {
	return downloadBlob(
		`/sft/exports/${encodeURIComponent(exportId)}/download`,
		`sft-${exportId}.zip`
	);
}
