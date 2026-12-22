import { describe, expect, it } from 'vitest';
import type { ConversationMessage } from '$lib/conversation/api';
import type { ChatToolResult, AgentTurn, TaskTranscriptEntry } from '$lib/agent/api';
import {
	buildChatPresentation,
	getChatSessionActivity,
	getTurnRecoveryState,
	getTurnNotice,
	getModelServiceErrorKey,
	getRecoveredChatProgress,
	getCurrentReadings,
	sanitizeStreamingCitationText,
	taskTranscriptRows
} from './conversationPresentation';

describe('getModelServiceErrorKey', () => {
	it('maps model failures to stable service messages', () => {
		expect(getModelServiceErrorKey('model_unavailable')).toBe(
			'researchAgent.modelServiceUnavailable'
		);
		expect(getModelServiceErrorKey('provider_timeout')).toBe('researchAgent.modelServiceTimeout');
		expect(getModelServiceErrorKey('model_response_invalid')).toBe(
			'researchAgent.modelServiceInvalidResponse'
		);
		expect(getModelServiceErrorKey('provider_error')).toBe('researchAgent.modelServiceUnavailable');
		expect(getModelServiceErrorKey('invalid_tool_batch')).toBeNull();
	});
});

describe('getTurnRecoveryState', () => {
	it('uses the persisted execution plan disposition for permission and stalled turns', () => {
		expect(
			getTurnRecoveryState({
				status: 'failed',
				completion_reason: null,
				execution_plan: {
					plan_id: 'plan-1',
					plan_version: 2,
					status: 'permission_denied',
					steps: []
				}
			})
		).toBe('permissionDenied');
		expect(
			getTurnRecoveryState({
				status: 'completed',
				completion_reason: 'model_answer',
				progress: {
					execution_plan: {
						plan_id: 'plan-2',
						plan_version: 3,
						status: 'stalled',
						steps: []
					}
				}
			})
		).toBe('noProgress');
		expect(
			getTurnRecoveryState({
				status: 'completed',
				completion_reason: 'model_answer',
				execution_plan: {
					plan_id: 'plan-3',
					plan_version: 4,
					status: 'resource_limited',
					steps: []
				}
			})
		).toBe('resourceLimited');
	});
});

describe('getTurnNotice', () => {
	const failed: AgentTurn = {
		status: 'failed',
		completion_reason: null,
		error_code: null,
		messages: [],
		warnings: [],
		pending_approval: null
	};
	it.each([
		['tokenizer_unavailable', 'researchAgent.tokenizerUnavailable'],
		['provider_timeout', 'researchAgent.modelServiceTimeout'],
		['model_unavailable', 'researchAgent.modelServiceUnavailable'],
		['http_status', 'researchAgent.modelServiceUnavailable'],
		['model_response_invalid', 'researchAgent.modelServiceInvalidResponse'],
		['context_window_exceeded', 'researchAgent.contextRecoveryFailed'],
		['private_internal_error', 'researchAgent.turnFailed']
	])('keeps a specific safe explanation for %s', (error_code, messageKey) => {
		expect(getTurnNotice({ ...failed, error_code })).toMatchObject({
			messageKey,
			isError: true,
			canContinue: false
		});
	});

	it('keeps permission rejection separate from a recoverable technical failure', () => {
		expect(
			getTurnNotice({
				...failed,
				execution_plan: {
					plan_id: 'plan-1',
					plan_version: 2,
					status: 'permission_denied',
					steps: []
				}
			})
		).toMatchObject({
			messageKey: 'researchAgent.permissionDeniedDescription',
			isError: true,
			canContinue: false
		});
	});

	it('keeps resource-limited turns continuable', () => {
		expect(
			getTurnNotice({
				...failed,
				status: 'completed',
				completion_reason: 'resource_budget'
			})
		).toMatchObject({ canContinue: true, isError: false });
	});

	it('does not expose an old plan failure while a turn runs or awaits approval', () => {
		const plan = {
			plan_id: 'plan-1',
			plan_version: 2,
			status: 'technical_failure' as const,
			steps: []
		};
		expect(
			getTurnNotice({ ...failed, status: 'approval_required', execution_plan: plan })
		).toBeNull();
		expect(
			getTurnRecoveryState({ status: 'running', completion_reason: null, execution_plan: plan })
		).toBeNull();
		expect(getTurnNotice({ ...failed, status: 'rejected', execution_plan: plan })).toBeNull();
	});

	it('does not turn successful research or scientific uncertainty into a failure', () => {
		expect(
			getTurnNotice({
				...failed,
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: ['Optional data is unavailable.']
			})
		).toBeNull();
		expect(
			getTurnNotice({
				...failed,
				status: 'completed',
				completion_reason: 'model_answer',
				execution_plan: {
					plan_id: 'plan-1',
					plan_version: 2,
					status: 'scientific_refusal',
					steps: []
				}
			})
		).toBeNull();
	});
});

describe('sanitizeStreamingCitationText', () => {
	it('hides complete and split citation markers until the persisted answer arrives', () => {
		expect(
			sanitizeStreamingCitationText(
				'The result [[cite:tbl_doc_abc_table_3]] is bounded by `blk_doc_abc_results_1`.'
			)
		).toBe('The result  is bounded by .');
		expect(sanitizeStreamingCitationText('The result [[cite:tbl_doc_abc')).toBe('The result ');
		expect(sanitizeStreamingCitationText('The result blk_doc_abc_')).toBe('The result ');
	});

	it('keeps ordinary research prose intact', () => {
		expect(sanitizeStreamingCitationText('The tensile strength is 334.2 MPa.')).toBe(
			'The tensile strength is 334.2 MPa.'
		);
	});
});

function message(
	messageId: string,
	role: ConversationMessage['role'],
	options: {
		content?: string;
		toolCallId?: string;
		toolName?: string;
		toolResult?: ChatToolResult;
	} = {}
): ConversationMessage {
	return {
		message_id: messageId,
		conversation_id: 'session_1',
		role,
		content: options.content ?? '',
		created_at: '2026-09-03T10:00:00+08:00',
		tool_call_id: role === 'tool' ? (options.toolCallId ?? null) : null,
		tool_calls:
			role === 'assistant' && options.toolCallId
				? [
						{
							tool_call_id: options.toolCallId,
							name: options.toolName!,
							arguments: {},
							position: 0
						}
					]
				: [],
		tool_result: options.toolResult ?? null,
		source_contexts: []
	};
}

function result(toolCallId: string, status: ChatToolResult['status'] = 'succeeded') {
	return {
		tool_call_id: toolCallId,
		status,
		data: {},
		resource_refs: [],
		warnings: [],
		error_code: null,
		error_message: null
	} satisfies ChatToolResult;
}

describe('buildChatPresentation', () => {
	it('shows exact pending passage metadata and keeps the latest received fragment during model work', () => {
		const question = message('question', 'user');
		const search = message('search-result', 'tool', {
			toolResult: {
				...result('search'),
				data: {
					matches: [
						{
							document_id: 'paper-a',
							document_title: 'Ti6Al4V treatment study',
							source_ref: 'results-1',
							page: 7,
							heading_path: '3.4 Tensile properties',
							content: 'Elongation increases at the first treatment level.'
						}
					]
				}
			}
		});
		const read = message('read', 'assistant', { toolCallId: 'read', toolName: 'read_source' });
		read.tool_calls[0].arguments = {
			document_id: 'paper-a',
			source_ref: 'results-1',
			source_kind: 'text_window'
		};
		const messages = [question, search, read];
		expect(getCurrentReadings(messages)).toEqual([
			{
				toolCallId: 'read',
				kind: 'passage',
				status: 'reading',
				title: 'Ti6Al4V treatment study',
				href: '',
				page: '7',
				heading: '3.4 Tensile properties',
				excerpt: 'Elongation increases at the first treatment level.',
				query: ''
			}
		]);
		const received = message('read-result', 'tool', {
			toolResult: {
				...result('read'),
				resource_refs: [
					{
						resource_type: 'source',
						resource_id: 'results-1',
						href: '/workspaces/c1/documents/paper-a?source_ref=results-1'
					}
				],
				data: {
					document_id: 'paper-a',
					source_ref: 'results-1',
					content: 'Complete passage with all comparisons.'
				}
			}
		});
		expect(getCurrentReadings([...messages, received])[0]).toMatchObject({
			status: 'received',
			href: '/workspaces/c1/documents/paper-a?source_ref=results-1',
			page: '7',
			excerpt: 'Complete passage with all comparisons.'
		});
		expect(getCurrentReadings([...messages, message('new-question', 'user')])).toEqual([]);
		expect(
			getCurrentReadings([
				...messages,
				message('failed', 'tool', { toolResult: result('read', 'failed') })
			])[0]
		).toMatchObject({ status: 'failed', excerpt: '' });
	});

	it('does not reuse an older Source version with the same reference', () => {
		const read = message('read-v2', 'assistant', {
			toolCallId: 'read-v2',
			toolName: 'read_source'
		});
		read.tool_calls[0].arguments = {
			document_id: 'paper-a',
			source_kind: 'text_window',
			source_ref: 'results-1'
		};
		const old = message('old-result', 'tool', {
			toolResult: {
				...result('old-read'),
				data: {
					document_id: 'paper-a',
					source_kind: 'text_window',
					source_ref: 'results-1',
					source_digest: 'old-digest',
					page: 2,
					content: 'Old parsed Source content.'
				}
			}
		});
		const current = message('current-result', 'tool', {
			toolResult: {
				...result('read-v2'),
				data: {
					document_id: 'paper-a',
					source_kind: 'text_window',
					source_ref: 'results-1',
					source_digest: 'new-digest',
					page: 8,
					content: 'Current reparsed Source content.'
				}
			}
		});
		const papers = message('papers', 'tool', {
			toolResult: {
				...result('papers'),
				data: {
					papers: [
						{
							document_id: 'paper-a',
							filename: 'Paper A',
							source_ref: 'results-1',
							source_digest: 'old-digest'
						},
						{
							document_id: 'paper-a',
							filename: 'Paper A',
							source_ref: 'results-1',
							source_digest: 'new-digest'
						}
					]
				}
			}
		});

		expect(
			getCurrentReadings([message('question', 'user'), papers, old, read, current])[0]
		).toMatchObject({
			status: 'received',
			page: '8',
			excerpt: 'Current reparsed Source content.'
		});
	});

	it('does not attach a different paper or source to a parallel pending read', () => {
		const question = message('question', 'user');
		const search = message('search-result', 'tool', {
			toolResult: {
				...result('search'),
				data: {
					matches: [
						{
							document_id: 'other-paper',
							source_ref: 'same-ref',
							page: 99,
							content: 'Unrelated passage'
						}
					]
				}
			}
		});
		const reads = message('reads', 'assistant', { toolCallId: 'a', toolName: 'read_source' });
		reads.tool_calls[0].arguments = { document_id: 'paper-a', source_ref: 'same-ref' };
		reads.tool_calls.push({
			tool_call_id: 'b',
			name: 'inspect_table',
			arguments: { document_id: 'paper-b', table_ref: 'table-2' },
			position: 1
		});
		const current = getCurrentReadings([question, search, reads]);
		expect(current).toHaveLength(2);
		expect(current[0]).toMatchObject({ page: '', excerpt: '', title: '', status: 'reading' });
		expect(current[1]).toMatchObject({ kind: 'table', status: 'reading' });
	});
	it('shows the actual passage returned while reading a section', () => {
		const read = message('section', 'assistant', {
			toolCallId: 'section',
			toolName: 'inspect_document_sources'
		});
		read.tool_calls[0].arguments = { document_id: 'paper-a', heading_path: '2. Methods' };
		const received = message('section-result', 'tool', {
			toolResult: {
				...result('section'),
				data: {
					document: { document_id: 'paper-a', title: 'Treatment comparison' },
					heading_path: '2. Methods',
					sources: [
						{ source_ref: 'heading', page: 3, heading_path: '2. Methods', content: '2. Methods' },
						{
							source_ref: 'method-1',
							page: 3,
							heading_path: '2. Methods',
							content: 'Samples were annealed for two hours.'
						}
					]
				}
			}
		});
		const papers = message('papers-result', 'tool', {
			toolResult: {
				...result('papers'),
				data: { papers: [{ document_id: 'paper-a', filename: 'Annealing study.pdf' }] }
			}
		});
		expect(
			getCurrentReadings([message('question', 'user'), papers, read, received])[0]
		).toMatchObject({
			kind: 'outline',
			status: 'received',
			title: 'Annealing study.pdf',
			page: '3',
			heading: '2. Methods',
			excerpt: 'Samples were annealed for two hours.'
		});
	});
	it('recovers only the current question progress and leaves unknown timing unset', () => {
		const current = message('current', 'user', { content: 'Compare matched tensile conditions' });
		const messages = [
			message('old-question', 'user'),
			message('old-call', 'assistant', { toolCallId: 'old', toolName: 'read_source' }),
			message('old-result', 'tool', { toolResult: result('old') }),
			current,
			message('read-a', 'assistant', { toolCallId: 'a', toolName: 'read_source' }),
			message('read-b', 'assistant', { toolCallId: 'b', toolName: 'read_source' }),
			message('result-a', 'tool', { toolResult: result('a', 'failed') })
		];
		expect(getRecoveredChatProgress(messages, Date.parse(current.created_at) + 65000)).toEqual({
			phase: 'recovering',
			requested_tool_count: 2,
			executed_tool_count: 1,
			elapsed_ms: 65000
		});
		expect(getRecoveredChatProgress([], Date.now())).not.toHaveProperty('elapsed_ms');
	});

	it('distinguishes running, approval, unconfirmed results and idle sessions', () => {
		const request = message('request', 'assistant', {
			toolCallId: 'write',
			toolName: 'create_paper_experiment_revision'
		});
		expect(getChatSessionActivity([], true, null)).toBe('running');
		expect(getChatSessionActivity([request], false, 'write')).toBe('approval');
		expect(getChatSessionActivity([request], false, null)).toBe('recovering');
		expect(
			getChatSessionActivity(
				[request, message('result', 'tool', { toolResult: result('write') })],
				false,
				null
			)
		).toBe('idle');
		expect(
			getChatSessionActivity(
				[request, message('queued-result', 'tool', { toolResult: result('write', 'queued') })],
				false,
				null
			)
		).toBe('recovering');
	});

	it('shows a partially completed reading group as in progress', () => {
		const items = buildChatPresentation([
			message('read-a', 'assistant', { toolCallId: 'a', toolName: 'browse_workspace_papers' }),
			message('result-a', 'tool', { toolResult: result('a') }),
			message('read-b', 'assistant', { toolCallId: 'b', toolName: 'browse_workspace_papers' })
		]);
		expect(items).toHaveLength(1);
		expect(items[0]).toMatchObject({ kind: 'activity', status: 'in_progress' });
	});

	it('does not expose capability discovery as a user research operation', () => {
		const items = buildChatPresentation([
			message('discover-call', 'assistant', {
				toolCallId: 'discover',
				toolName: 'discover_research_tools'
			}),
			message('discover-result', 'tool', {
				toolResult: result('discover')
			}),
			message('read-call', 'assistant', {
				toolCallId: 'read',
				toolName: 'inspect_document_sources'
			}),
			message('read-result', 'tool', { toolResult: result('read') })
		]);

		expect(items).toHaveLength(1);
		expect(items[0]).toMatchObject({ kind: 'activity' });
		if (items[0].kind !== 'activity') return;
		expect(items[0].operations.map((operation) => operation.toolName)).toEqual([
			'inspect_document_sources'
		]);
	});

	it('compresses consecutive routine tool calls into one research activity group', () => {
		const items = buildChatPresentation([
			message('user_1', 'user', { content: 'Which findings support this question?' }),
			message('call_1', 'assistant', {
				toolCallId: 'tool_1',
				toolName: 'get_workspace_context'
			}),
			message('result_1', 'tool', { toolCallId: 'tool_1', toolResult: result('tool_1') }),
			message('call_2', 'assistant', {
				toolCallId: 'tool_2',
				toolName: 'browse_workspace_papers'
			}),
			message('result_2', 'tool', { toolCallId: 'tool_2', toolResult: result('tool_2') }),
			message('assistant_1', 'assistant', { content: 'Two findings address the question.' })
		]);

		expect(items.map((item) => item.kind)).toEqual(['message', 'activity', 'message']);
		const activity = items[1];
		expect(activity.kind).toBe('activity');
		if (activity.kind !== 'activity') return;
		expect(activity.operations).toHaveLength(2);
		expect(activity.status).toBe('completed');
		expect(activity.artifacts).toEqual([]);
	});

	it('keeps reviewable research outputs available as standalone artifacts', () => {
		const items = buildChatPresentation([
			message('call_1', 'assistant', {
				toolCallId: 'tool_1',
				toolName: 'propose_objective_drafts'
			}),
			message('result_1', 'tool', { toolCallId: 'tool_1', toolResult: result('tool_1') })
		]);

		const activity = items[0];
		expect(activity.kind).toBe('activity');
		if (activity.kind !== 'activity') return;
		expect(activity.artifacts).toHaveLength(1);
		expect(activity.artifacts[0].toolName).toBe('propose_objective_drafts');
	});

	it('keeps Source, draft, quality, derivation, and plan results reviewable', () => {
		const toolNames = [
			'search_sources',
			'read_source',
			'inspect_table',
			'confirm_objective',
			'propose_paper_experiment_draft',
			'propose_objective_drafts',
			'assess_objective_quality',
			'derive_objective',
			'propose_research_plan',
			'create_research_plan'
		];
		const items = buildChatPresentation([
			message('call_context', 'assistant', {
				toolCallId: 'tool_context',
				toolName: 'get_workspace_context'
			}),
			message('result_context', 'tool', {
				toolCallId: 'tool_context',
				toolResult: result('tool_context')
			}),
			...toolNames.flatMap((toolName, index) => [
				message(`call_${index}`, 'assistant', {
					toolCallId: `tool_${index}`,
					toolName
				}),
				message(`result_${index}`, 'tool', {
					toolCallId: `tool_${index}`,
					toolResult: result(`tool_${index}`)
				})
			])
		]);

		const activity = items[0];
		expect(activity.kind).toBe('activity');
		if (activity.kind !== 'activity') return;
		expect(activity.artifacts.map((item) => item.toolName)).toEqual(toolNames);
	});

	it('marks a failed operation so its details can open automatically', () => {
		const items = buildChatPresentation([
			message('call_1', 'assistant', {
				toolCallId: 'tool_1',
				toolName: 'inspect_document_sources'
			}),
			message('result_1', 'tool', {
				toolCallId: 'tool_1',
				toolResult: result('tool_1', 'failed')
			})
		]);

		const activity = items[0];
		expect(activity.kind).toBe('activity');
		if (activity.kind !== 'activity') return;
		expect(activity.status).toBe('failed');
	});

	it('does not let a standalone artifact failure relabel successful routine work', () => {
		const items = buildChatPresentation([
			message('call_1', 'assistant', {
				toolCallId: 'tool_1',
				toolName: 'get_workspace_context'
			}),
			message('result_1', 'tool', { toolCallId: 'tool_1', toolResult: result('tool_1') }),
			message('call_2', 'assistant', {
				toolCallId: 'tool_2',
				toolName: 'propose_objective_drafts'
			}),
			message('result_2', 'tool', {
				toolCallId: 'tool_2',
				toolResult: result('tool_2', 'failed')
			})
		]);

		const activity = items[0];
		expect(activity.kind).toBe('activity');
		if (activity.kind !== 'activity') return;
		expect(activity.artifacts).toHaveLength(1);
		expect(activity.status).toBe('completed');
	});
});

describe('Task transcript projection', () => {
	const entry = (
		kind: TaskTranscriptEntry['kind'],
		sequence: number,
		extra: Partial<TaskTranscriptEntry> = {}
	): TaskTranscriptEntry => ({
		entry_id: `entry-${sequence}`,
		task_id: 'task-1',
		sequence,
		checkpoint_revision: sequence,
		kind,
		operation_id: 'operation-1',
		tool_call_id: 'call-1',
		tool_name: 'read_source',
		...extra
	});

	it('joins a committed operation request and result without Conversation messages', () => {
		const rows = taskTranscriptRows([
			entry('tool_use', 1),
			entry('tool_result', 2, {
				summary: 'Read Paper A · Methods · p. 8',
				safe_output: 'The hold time was 30 minutes.',
				artifacts: [
					{
						artifact_id: 'artifact-1',
						kind: 'source',
						title: 'Paper A · Methods',
						summary: 'Read Paper A · Methods · p. 8',
						href: '/workspaces/ws-1/documents/doc-a?source_ref=methods',
						image_url: null,
						alt: null,
						page: 8,
						heading_path: 'Methods',
						caption: null
					}
				]
			}),
			entry('final_message_ref', 3)
		]);
		expect(rows).toHaveLength(1);
		expect(rows[0]).toMatchObject({
			kind: 'tool',
			id: 'operation-1',
			name: 'read_source',
			result: {
				kind: 'tool_result',
				safe_output: 'The hold time was 30 minutes.',
				artifacts: [{ kind: 'source', page: 8 }]
			}
		});
	});

	it('preserves narration between parallel reads and puts each result on its own request', () => {
		const note = (sequence: number, text: string) =>
			entry('narration', sequence, { text, model_turn_id: 'turn1' });
		const rows = taskTranscriptRows([
			note(1, 'Reading '),
			note(2, 'Methods'),
			entry('tool_use', 3),
			note(4, 'Compare Table 1'),
			entry('tool_use', 5, { operation_id: 'second' }),
			entry('error', 6, { operation_id: 'second' }),
			entry('tool_result', 7)
		]);
		expect(rows).toMatchObject([
			{ kind: 'narration', text: 'Reading Methods' },
			{ id: 'operation-1', result: { sequence: 7 } },
			{ kind: 'narration', text: 'Compare Table 1' },
			{ id: 'second', result: { kind: 'error' } }
		]);
	});

	it('replaces a failed tool attempt when the same tool is retried', () => {
		const rows = taskTranscriptRows([
			entry('tool_use', 1),
			entry('error', 2, { summary: 'Operation failed.' }),
			entry('tool_use', 3, { operation_id: 'operation-2', tool_call_id: 'call-2' }),
			entry('tool_result', 4, {
				operation_id: 'operation-2',
				tool_call_id: 'call-2',
				summary: 'Preview completed.'
			})
		]);
		expect(rows).toMatchObject([
			{ kind: 'tool', id: 'operation-2', result: { summary: 'Preview completed.' } }
		]);
	});
});
