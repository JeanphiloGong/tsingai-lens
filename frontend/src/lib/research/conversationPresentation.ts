import type {
	ChatExecutionPlan,
	ChatProgress,
	AgentTurn,
	TaskSnapshot,
	TaskTranscriptEntry
} from '$lib/agent/api';
import type { ConversationMessage } from '$lib/conversation/api';

type RecoveryState =
	| 'resourceLimited'
	| 'technicalFailure'
	| 'noProgress'
	| 'permissionDenied'
	| null;

export function getTurnRecoveryState(
	turn: Pick<AgentTurn | TaskSnapshot, 'status' | 'completion_reason'> & {
		execution_plan?: ChatExecutionPlan | null;
		progress?: Pick<ChatProgress, 'execution_plan'>;
	}
): RecoveryState {
	if (
		turn.status === 'running' ||
		turn.status === 'approval_required' ||
		turn.status === 'rejected'
	)
		return null;
	const plan = turn.execution_plan ?? turn.progress?.execution_plan ?? null;
	if (plan?.status === 'permission_denied') return 'permissionDenied';
	if (plan?.status === 'stalled') return 'noProgress';
	if (plan?.status === 'technical_failure') return 'technicalFailure';
	if (plan?.status === 'resource_limited') return 'resourceLimited';
	if (turn.status === 'failed' || turn.status === 'interrupted') return 'technicalFailure';
	if (turn.status !== 'completed') return null;
	if (
		turn.completion_reason === 'resource_budget' ||
		turn.completion_reason === 'emergency_ceiling'
	)
		return 'resourceLimited';
	return turn.completion_reason === 'no_progress' ? 'noProgress' : null;
}

/** Map backend model failures to stable, user-facing translation keys. */
export function getModelServiceErrorKey(errorCode: string | null | undefined): string | null {
	switch (errorCode) {
		case 'context_window_exceeded':
		case 'context_compaction_unavailable':
			return 'researchAgent.contextRecoveryFailed';
		case 'provider_timeout':
			return 'researchAgent.modelServiceTimeout';
		case 'model_response_invalid':
			return 'researchAgent.modelServiceInvalidResponse';
		case 'model_unavailable':
		case 'final_answer_unavailable':
		case 'provider_error':
		case 'http_status':
		case 'provider_connection_error':
		case 'provider_rate_limited':
		case 'transient_provider_error':
		case 'unclassified_provider_error':
		case 'quota_exhausted':
			return 'researchAgent.modelServiceUnavailable';
		default:
			return null;
	}
}

/** Derive one terminal notice from the current turn, including restored snapshots. */
export function getTurnNotice(turn: AgentTurn | TaskSnapshot | null) {
	if (!turn) return null;
	if (turn.status === 'cancelled')
		return {
			messageKey: 'researchAgent.responseStopped',
			titleKey: null,
			isError: false,
			canContinue: false
		};
	const recovery = getTurnRecoveryState(turn);
	if (!recovery) return null;
	const specificReason = getModelServiceErrorKey(turn.error_code);
	const messageKey =
		specificReason ??
		(turn.status === 'interrupted'
			? 'researchAgent.responseInterrupted'
			: recovery === 'technicalFailure'
				? 'researchAgent.turnFailed'
				: `researchAgent.${recovery}Description`);
	return {
		messageKey,
		titleKey:
			recovery === 'technicalFailure' || specificReason || turn.status === 'interrupted'
				? null
				: `researchAgent.${recovery}`,
		isError:
			Boolean(specificReason) || recovery === 'technicalFailure' || recovery === 'permissionDenied',
		canContinue:
			(turn.status === 'completed' && (recovery === 'resourceLimited' || recovery === 'noProgress')) ||
			(turn.status === 'interrupted' && !specificReason)
	};
}

const completeCitationMarker = /\[\[cite:[^\]\r\n]+\]\]/g;
const completeInternalSourceId =
	/(?<![A-Za-z0-9_-])(?:blk|tbl|fig)_doc_[A-Za-z0-9]+(?:[_-][A-Za-z0-9.-]+)+(?![A-Za-z0-9_-])/g;
const quotedInternalSourceId = /`(?:blk|tbl|fig)_doc_[A-Za-z0-9]+(?:[_-][A-Za-z0-9.-]+)+`/g;
const partialCitationMarker = /\[\[cite:[^\]\r\n]*$/;
const partialInternalSourceId = /(?<![A-Za-z0-9_-])(?:blk|tbl|fig)_doc_[A-Za-z0-9_-]*$/;

/** Keep transient model markers and source identities out of the live answer. */
export function sanitizeStreamingCitationText(content: string): string {
	const text = content
		.replace(completeCitationMarker, '')
		.replace(quotedInternalSourceId, '')
		.replace(completeInternalSourceId, '')
		.replace(partialCitationMarker, '')
		.replace(partialInternalSourceId, '');
	return text;
}

export type ChatSessionActivity = 'running' | 'approval' | 'recovering' | 'idle' | 'unavailable';

export function getChatSessionActivity(
	messages: ConversationMessage[],
	running: boolean,
	pendingApprovalId: string | null
): ChatSessionActivity {
	if (pendingApprovalId) return 'approval';
	if (running) return 'running';
	const completed = new Set(
		messages
			.filter((message) => message.tool_result?.status !== 'queued')
			.map((message) => message.tool_result?.tool_call_id)
	);
	return messages.some((message) =>
		message.tool_calls.some((call) => !completed.has(call.tool_call_id))
	)
		? 'recovering'
		: 'idle';
}

export function getRecoveredChatProgress(
	messages: ConversationMessage[],
	now: number
): ChatProgress {
	const questionIndex = messages.map((message) => message.role).lastIndexOf('user');
	const currentTurn = questionIndex < 0 ? [] : messages.slice(questionIndex);
	const calls = currentTurn.flatMap((message) => message.tool_calls);
	const completed = new Set(
		currentTurn
			.filter((message) => message.tool_result?.status !== 'queued')
			.map((message) => message.tool_result?.tool_call_id)
	);
	const started = Date.parse(currentTurn[0]?.created_at ?? '');
	return {
		phase: 'recovering',
		requested_tool_count: calls.length,
		executed_tool_count: calls.filter((call) => completed.has(call.tool_call_id)).length,
		...(Number.isFinite(started) ? { elapsed_ms: Math.max(0, now - started) } : {})
	};
}

export type CurrentReading = {
	toolCallId: string;
	kind: 'passage' | 'table' | 'search' | 'outline';
	status: 'reading' | 'received' | 'failed';
	title: string;
	href: string;
	page: string;
	heading: string;
	excerpt: string;
	query: string;
};

export function getCurrentReadings(messages: ConversationMessage[]): CurrentReading[] {
	const questionIndex = messages.map((message) => message.role).lastIndexOf('user');
	if (questionIndex < 0) return [];
	const kinds = {
		read_source: 'passage',
		inspect_table: 'table',
		search_sources: 'search',
		inspect_document_sources: 'outline'
	} as const;
	const operations = operationsFrom(messages.slice(questionIndex)).filter(
		(operation) => operation.toolName && operation.toolName in kinds
	);
	const pending = operations.filter((operation) => !operation.resultMessage);
	const current = pending.length ? pending : operations.slice(-1);
	const records: Record<string, unknown>[] = [];
	for (const message of messages) {
		for (const source of message.source_contexts) records.push(source);
		const data = message.tool_result?.data;
		if (!data || message.tool_result?.status !== 'succeeded') continue;
		const document =
			data.document && typeof data.document === 'object'
				? (data.document as Record<string, unknown>)
				: {};
		records.push({ ...document, ...data });
		for (const key of ['sources', 'matches', 'papers', 'evidence']) {
			if (!Array.isArray(data[key])) continue;
			for (const item of data[key]) {
				if (item && typeof item === 'object') records.push({ ...document, ...item });
			}
		}
	}
	return current.map((operation) => {
		const request =
			operation.requestMessage?.tool_calls.find(
				(call) => call.tool_call_id === operation.toolCallId
			)?.arguments ?? {};
		const result = operation.resultMessage?.tool_result;
		const data = result?.status === 'succeeded' ? result.data : {};
		const documentId =
			request.document_id ??
			(Array.isArray(request.document_ids) && request.document_ids.length === 1
				? request.document_ids[0]
				: null);
		const sourceRef = request.source_ref ?? request.table_ref;
		const text = (value: unknown) => (typeof value === 'string' ? value.trim() : '');
		const sourceKind = text(request.source_kind ?? data.source_kind);
		const sourceDigest = text(request.source_digest ?? data.source_digest);
		const paperRecords = documentId
			? records.filter(
					(item) =>
						item.document_id === documentId &&
						(!sourceRef || (item.source_ref ?? item.table_ref) === sourceRef) &&
						(!sourceKind || !item.source_kind || text(item.source_kind) === sourceKind) &&
						(!sourceDigest || text(item.source_digest) === sourceDigest)
				)
			: [];
		const internalHref = (value: unknown) => {
			const href = text(value);
			return href.startsWith('/workspaces/') ? href : '';
		};
		const sectionSources = Array.isArray(data.sources)
			? data.sources.filter(
					(item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object'
				)
			: [];
		const sectionSource =
			sectionSources.find(
				(item) => text(item.content) && text(item.content) !== text(item.heading_path)
			) ?? sectionSources[0];
		const source = sourceRef
			? (Object.assign(
					{},
					...paperRecords.filter(
						(item) =>
							(item.source_ref ?? item.table_ref) === sourceRef &&
							(!sourceKind || !item.source_kind || text(item.source_kind) === sourceKind) &&
							(!sourceDigest || text(item.source_digest) === sourceDigest)
					)
				) as Record<string, unknown>)
			: sectionSource;
		const title =
			(paperRecords
				.map((item) => text(item.filename))
				.find(Boolean) ||
				paperRecords
					.map(
						(item) => text(item.document_title) || text(item.title) || text(item.filename)
					)
					.find(Boolean)) ??
			'';
		const context = messages
			.slice(questionIndex)
			.flatMap((message) => message.source_contexts)
			.find(
				(item) =>
					item.document_id === documentId &&
					(!sourceRef || item.source_ref === sourceRef) &&
					(!sourceKind || !item.source_kind || item.source_kind === sourceKind) &&
					(!sourceDigest || item.source_digest === sourceDigest)
			);
		const resultHref = result?.resource_refs
			.map((resource) => internalHref(resource.href))
			.find(Boolean);
		const href = resultHref || internalHref(context?.resource_ref.href);
		const page = data.page ?? source?.page ?? request.page;
		return {
			toolCallId: operation.toolCallId,
			kind: kinds[operation.toolName as keyof typeof kinds],
			status: !result ? 'reading' : result.status === 'failed' ? 'failed' : 'received',
			title,
			href,
			page: typeof page === 'number' || typeof page === 'string' ? String(page) : '',
			heading: text(data.heading_path ?? source?.heading_path ?? request.heading_path),
			excerpt:
				result?.status === 'failed'
					? ''
					: text(
							data.content ??
								data.table_markdown ??
								source?.content ??
								source?.source_excerpt ??
								source?.excerpt
						).slice(0, 420),
			query: text(request.query)
		};
	});
}

const reviewableResultTools = new Set([
	'propose_paper_experiment_draft',
	'create_paper_experiment_revision',
	'create_objective_candidate',
	'confirm_objective',
	'create_research_plan',
	'derive_objective',
	'assess_objective_quality',
	'inspect_table',
	'inspect_objective_analysis',
	'inspect_research_process',
	'preview_research_scope',
	'propose_objective_drafts',
	'propose_research_plan',
	'read_source',
	'search_sources',
	'start_objective_analysis',
	'start_research_process'
]);

// Capability discovery is an implementation detail of the agent loop. It is
// useful for execution, but it is not a research action the user performed.
const hiddenPresentationTools = new Set(['discover_research_tools']);

export type ToolActivityOperation = {
	toolCallId: string;
	toolName: string | null;
	requestMessage: ConversationMessage | null;
	resultMessage: ConversationMessage | null;
	transcriptStatus?: 'pending' | 'completed' | 'failed';
	transcriptSummary?: string | null;
	transcriptExcerpt?: string | null;
};

export type ToolArtifact = ToolActivityOperation & {
	artifactKind: 'source' | 'table' | 'image' | 'text';
};

export type ToolActivityGroup = {
	kind: 'activity';
	id: string;
	operations: ToolActivityOperation[];
	artifacts: ToolArtifact[];
	status: 'completed' | 'in_progress' | 'pending' | 'failed';
};

export type ChatPresentationItem =
	| {
			kind: 'message';
			id: string;
			message: ConversationMessage;
	  }
	| ToolActivityGroup;

function isToolActivity(message: ConversationMessage) {
	return Boolean(message.tool_calls.length || message.tool_result);
}

function operationsFrom(messages: ConversationMessage[]) {
	const operations: ToolActivityOperation[] = [];

	for (const message of messages) {
		for (const request of message.tool_calls) {
			operations.push({
				toolCallId: request.tool_call_id,
				toolName: request.name,
				requestMessage: message,
				resultMessage: null
			});
		}
		const toolCallId = message.tool_result?.tool_call_id ?? message.tool_call_id;
		if (!toolCallId) continue;
		let operation = operations.find((candidate) => candidate.toolCallId === toolCallId);
		if (!operation) {
			operation = {
				toolCallId,
				toolName: null,
				requestMessage: null,
				resultMessage: null
			};
			operations.push(operation);
		}
		if (message.tool_result) operation.resultMessage = message;
	}

	return operations;
}

function activityStatus(operations: ToolActivityOperation[]) {
	if (operations.some((operation) => operation.transcriptStatus === 'failed')) {
		return 'failed' as const;
	}
	if (operations.some((operation) => operation.transcriptStatus === 'pending')) {
		return 'in_progress' as const;
	}
	if (operations.some((operation) => operation.resultMessage?.tool_result?.status === 'failed')) {
		return 'failed' as const;
	}
	if (operations.some((operation) => operation.resultMessage?.tool_result?.status === 'queued')) {
		return 'in_progress' as const;
	}
	if (operations.some((operation) => operation.resultMessage === null)) {
		return operations.some((operation) => operation.resultMessage !== null)
			? 'in_progress'
			: 'pending';
	}
	return 'completed' as const;
}

export function operationsFromTranscript(
	entries: TaskTranscriptEntry[]
): ToolActivityOperation[] {
	const operations = new Map<string, ToolActivityOperation>();
	for (const entry of [...entries].sort((a, b) => a.sequence - b.sequence)) {
		if (!entry.operation_id) continue;
		const operation = operations.get(entry.operation_id) ?? {
			toolCallId: entry.tool_call_id ?? entry.operation_id,
			toolName: entry.tool_name ?? null,
			requestMessage: null,
			resultMessage: null
		};
		if (entry.tool_name) operation.toolName = entry.tool_name;
		if (entry.kind === 'tool_use') operation.transcriptStatus = 'pending';
		if (entry.kind === 'tool_result' || entry.kind === 'error') {
			operation.transcriptStatus = entry.kind === 'error' ? 'failed' : 'completed';
			operation.transcriptSummary = entry.summary;
			operation.transcriptExcerpt = entry.safe_output;
		}
		operations.set(entry.operation_id, operation);
	}
	return [...operations.values()];
}

export function transcriptStatus(
	entries: TaskTranscriptEntry[]
): ToolActivityGroup['status'] {
	if (entries.some((entry) => entry.kind === 'error')) return 'failed';
	const requested = new Set(
		entries
			.filter((entry) => entry.kind === 'tool_use')
			.map((entry) => entry.operation_id)
			.filter((value): value is string => Boolean(value))
	);
	const completed = new Set(
		entries
			.filter((entry) => entry.kind === 'tool_result')
			.map((entry) => entry.operation_id)
			.filter((value): value is string => Boolean(value))
	);
	if ([...requested].some((operationId) => !completed.has(operationId))) return 'in_progress';
	return requested.size ? 'completed' : 'pending';
}

function appendActivity(
	items: ChatPresentationItem[],
	activityMessages: ConversationMessage[],
	pendingApprovalToolCallId: string | null
) {
	if (!activityMessages.length) return;
	const operations = operationsFrom(activityMessages).filter(
		(operation) =>
			operation.toolCallId !== pendingApprovalToolCallId &&
			!hiddenPresentationTools.has(operation.toolName ?? '')
	);
	if (!operations.length) return;
	const artifacts = operations
		.filter(
			(operation) =>
				operation.resultMessage !== null &&
				operation.toolName !== null &&
				reviewableResultTools.has(operation.toolName)
		)
		.map((operation) => ({
			...operation,
			artifactKind: artifactKind(operation)
		}));
	items.push({
		kind: 'activity',
		id: `activity-${activityMessages[0].message_id}`,
		operations,
		artifacts,
		status: activityStatus(
			operations.filter(
				(operation) => !artifacts.some((artifact) => artifact.toolCallId === operation.toolCallId)
			)
		)
	});
}

function artifactKind(operation: ToolActivityOperation): ToolArtifact['artifactKind'] {
	const data = operation.resultMessage?.tool_result?.data;
	if (Array.isArray(data?.images) && data.images.length) return 'image';
	if (operation.toolName === 'inspect_table') return 'table';
	if (operation.toolName === 'read_source' || operation.toolName === 'search_sources') {
		return 'source';
	}
	return 'text';
}

export function buildChatPresentation(
	messages: ConversationMessage[],
	pendingApprovalToolCallId: string | null = null
): ChatPresentationItem[] {
	const items: ChatPresentationItem[] = [];
	let activityMessages: ConversationMessage[] = [];

	const flushActivity = () => {
		if (!activityMessages.length) return;
		appendActivity(items, activityMessages, pendingApprovalToolCallId);
		activityMessages = [];
	};

	for (const message of messages) {
		if (isToolActivity(message)) {
			if (message.role === 'assistant' && message.content.trim()) {
				flushActivity();
				items.push({ kind: 'message', id: `message-${message.message_id}`, message });
			}
			activityMessages.push(message);
			continue;
		}

		flushActivity();
		items.push({ kind: 'message', id: `message-${message.message_id}`, message });
	}

	flushActivity();
	return items;
}

export function formatTime(value: string) {
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return '';
	return new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit' }).format(date);
}
