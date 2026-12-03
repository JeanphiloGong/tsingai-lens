import { page as browserPage, userEvent } from 'vitest/browser';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-svelte';
import { authState } from '../../../_shared/authState';
import { fetchCurrentSession, login, logout } from '../../../_shared/auth';
import { workspaces } from '$lib/workspace/workspaces';
import { language } from '../../../_shared/i18n';

import type { ConversationMessage } from '$lib/conversation/api';
import type {
	TaskSnapshot,
	Operation,
	ChatToolResult,
	TaskState,
	AgentTurn
} from '$lib/agent/api';

type AssistantPageState = {
	params: { id: string };
	url: URL;
};

const { pageStore, setPage, fetchMock } = vi.hoisted(() => {
	const subscribers = new Set<(value: AssistantPageState) => void>();
	let current: AssistantPageState = {
		params: { id: 'col_123' },
		url: new URL('http://localhost/workspaces/col_123/assistant')
	};

	return {
		pageStore: {
			subscribe(run: (value: AssistantPageState) => void) {
				run(current);
				subscribers.add(run);
				return () => subscribers.delete(run);
			}
		},
		setPage(next: AssistantPageState) {
			current = next;
			for (const run of subscribers) run(next);
		},
		fetchMock: vi.fn()
	};
});

vi.mock('$app/stores', () => ({ page: pageStore }));
let modelDirectoryRequests = 0;
let modelDirectoryStatus = 200;
let modelDirectoryItems = [
	{ connection_id: 'lab-a', display_name: 'Lab A', model: 'model-a' },
	{ connection_id: 'lab-b', display_name: 'Lab B', model: 'model-b' }
];

vi.stubGlobal('fetch', (input: string | URL | Request, init?: RequestInit) => {
	if (requestPath(input) === '/api/v1/model-connections') {
		modelDirectoryRequests += 1;
		return Promise.resolve(
			jsonResponse(
				{ items: modelDirectoryItems },
				modelDirectoryStatus,
				'Service temporarily unavailable.'
			)
		);
	}
	return fetchMock(input, init);
});

const Page = (await import('./+page.svelte')).default;
const Conversation = (await import('./ResearchConversation.svelte')).default;

const createdAt = '2026-08-19T08:00:00+00:00';
const session = {
	conversation_id: 'chat_1',
	user_id: 'researcher_1',
	workspace_id: 'col_123',
	created_at: createdAt,
	updated_at: createdAt
};

function jsonResponse(data: unknown, code = 200, message = 'success') {
	return new Response(JSON.stringify({ code, message, data, meta: null }), {
		status: 200,
		headers: { 'Content-Type': 'application/json' }
	});
}

function streamResponse(turn: AgentTurn, deltas: string[] = [], delayMs = 0) {
	const encoder = new TextEncoder();
	const event = (name: string, data: unknown) =>
		encoder.encode(`event: ${name}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`);
	if (!delayMs) {
		return new Response(
			new Blob([...deltas.map((content) => event('text_delta', { content })), event('turn', turn)]),
			{ headers: { 'Content-Type': 'text/event-stream' } }
		);
	}
	return new Response(
		new ReadableStream({
			start(controller) {
				const [first = '', ...remaining] = deltas;
				if (first) controller.enqueue(event('text_delta', { content: first }));
				setTimeout(() => {
					for (const content of remaining) {
						controller.enqueue(event('text_delta', { content }));
					}
					controller.enqueue(event('turn', turn));
					controller.close();
				}, delayMs);
			}
		}),
		{ headers: { 'Content-Type': 'text/event-stream' } }
	);
}

function requestPath(input: string | URL | Request) {
	const raw =
		typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
	return new URL(raw, 'http://localhost').pathname;
}

function requestMethod(input: string | URL | Request, init?: RequestInit) {
	return input instanceof Request ? input.method : (init?.method ?? 'GET');
}

function requestBody(input: string | URL | Request, init?: RequestInit) {
	const body = input instanceof Request ? null : init?.body;
	return typeof body === 'string' ? JSON.parse(body) : null;
}

function message(
	messageId: string,
	role: ConversationMessage['role'],
	content: string,
	overrides: Partial<ConversationMessage> = {}
): ConversationMessage {
	return {
		message_id: messageId,
		conversation_id: session.conversation_id,
		role,
		content,
		created_at: createdAt,
		tool_call_id: null,
		tool_calls: [],

		tool_result: null,
		source_contexts: [],
		...overrides
	};
}

function baseToolResult(toolCallId: string): ChatToolResult {
	return {
		tool_call_id: toolCallId,
		status: 'succeeded',
		data: {},
		resource_refs: [],
		warnings: [],
		error_code: null,
		error_message: null
	};
}

function pendingCall(overrides: Partial<Operation> = {}): Operation {
	return {
		tool_call_id: 'call_write_1',
		operation_id: 'op_write_1',
		task_id: 'task_write_1',
		assistant_message_id: 'msg_call_write',
		position: 0,
		name: 'create_objective_candidate',
		arguments: {
			question: 'How does energy input affect grain morphology?',
			variables: ['energy input'],
			outcomes: ['grain morphology']
		},
		arguments_digest: 'digest_exact_1',
		risk: 'write',
		status: 'approval_required',
		started_at: null,
		finished_at: null,
		error_code: null,
		decision_user_id: null,
		decision_arguments_digest: null,
		decided_at: null,
		...overrides
	};
}

function installApi({
	trajectory = { feedback: [], items: [], pending_approval: null },
	messageTurn,
	messageDeltas = [],
	messageDelayMs = 0,
	decisionTurn,
	uploadDocument,
	prepareDocument
}: {
	trajectory?: Pick<
		TaskState,
		'items' | 'feedback' | 'pending_approval' | 'retryable_decision' | 'response'
	>;
	messageTurn?: AgentTurn;
	messageDeltas?: string[];
	messageDelayMs?: number;
	decisionTurn?: AgentTurn;
	uploadDocument?: (file: File) => Response | Promise<Response>;
	prepareDocument?: (documentId: string) => Response | Promise<Response>;
} = {}) {
	fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
		const path = requestPath(input);
		const method = requestMethod(input, init);
		if (path === '/api/v1/conversations' && method === 'GET') {
			return Promise.resolve(jsonResponse({ items: [session], limit: 12, offset: 0 }));
		}
		if (path === '/api/v1/workspaces/col_123/objectives' && method === 'GET') {
			return Promise.resolve(
				jsonResponse({
					workspace_id: 'col_123',
					objectives: [
						{
							objective_id: 'obj_energy_1',
							question: 'How does laser energy affect Ti-6Al-4V strength?',
							confirmation_status: 'candidate'
						}
					]
				})
			);
		}
		if (path === '/api/v1/conversations' && method === 'POST') {
			return Promise.resolve(jsonResponse(session, 200, 'Request failed.'));
		}
		if (path === `/api/v1/conversations/${session.conversation_id}` && method === 'GET') {
			return Promise.resolve(jsonResponse(session));
		}
		if (path === `/api/v1/conversations/${session.conversation_id}/messages` && method === 'GET') {
			return Promise.resolve(jsonResponse(trajectory));
		}
		if (path === `/api/v1/conversations/${session.conversation_id}/messages` && method === 'POST') {
			return Promise.resolve(streamResponse(messageTurn!, messageDeltas, messageDelayMs));
		}
		if (
			path === `/api/v1/conversations/${session.conversation_id}/tool-calls/call_write_1/decision` &&
			method === 'POST'
		) {
			return Promise.resolve(jsonResponse(decisionTurn));
		}
		if (path === '/api/v1/workspaces/col_123/documents' && method === 'POST') {
			const file = init?.body instanceof FormData ? init.body.get('file') : null;
			return uploadDocument && file instanceof File
				? Promise.resolve(uploadDocument(file))
				: Promise.resolve(jsonResponse({}, 200000, 'Unexpected document upload'));
		}
		const preparationMatch = path.match(
			/^\/api\/v1\/workspaces\/col_123\/documents\/([^/]+)\/preparation$/
		);
		if (preparationMatch && method === 'POST') {
			return prepareDocument
				? Promise.resolve(prepareDocument(decodeURIComponent(preparationMatch[1])))
				: Promise.resolve(jsonResponse({}, 200000, 'Unexpected document preparation'));
		}
		return Promise.resolve(jsonResponse({}, 200000, `Unexpected ${method} ${path}`));
	});
}

function uploadedDocument(file: File, documentId = 'doc_upload_1') {
	return {
		document_id: documentId,
		filename: file.name,
		storage_key: `col_123/input/${documentId}.pdf`,
		sha256: 'a'.repeat(64),
		media_type: file.type,
		status: 'stored',
		size_bytes: file.size,
		created_at: createdAt,
		updated_at: createdAt,
		parser_version: null,
		document_analysis_version: null,
		source_fingerprint: null,
		profile_fingerprint: null,
		preparation_fingerprint: null
	};
}

function queuedPreparation(documentId = 'doc_upload_1') {
	return {
		run_id: `run_${documentId}`,
		workspace_id: 'col_123',
		pipeline_name: 'document_preparation',
		scope_type: 'document',
		scope_id: documentId,
		mode: 'standard',
		input_fingerprint: null,
		status: 'queued',
		current_node: 'queued',
		progress_percent: 0,
		progress_detail: { phase: 'queued' },
		nodes: {},
		errors: [],
		warnings: [],
		stats: {},
		context: {},
		created_at: createdAt,
		updated_at: createdAt,
		started_at: null,
		finished_at: null
	};
}

async function renderReady() {
	render(Page);
	const composer = browserPage.getByLabelText('Message', { exact: true });
	await expect.element(composer).toBeEnabled();
	return composer;
}

async function send(text: string, composer?: Awaited<ReturnType<typeof renderReady>>) {
	const activeComposer = composer ?? (await renderReady());
	await activeComposer.fill(text);
	await browserPage.getByRole('button', { name: 'Send' }).click();
}

describe('workspaces/[id]/assistant Research Agent', () => {
	beforeEach(() => {
		modelDirectoryRequests = 0;
		modelDirectoryStatus = 200;
		modelDirectoryItems = [
			{ connection_id: 'lab-a', display_name: 'Lab A', model: 'model-a' },
			{ connection_id: 'lab-b', display_name: 'Lab B', model: 'model-b' }
		];
		localStorage.clear();
		language.set('en');
		sessionStorage.clear();
		workspaces.set([]);
		authState.set({
			status: 'authenticated',
			user: { user_id: session.user_id, email: 'researcher@example.test' }
		});
		setPage({
			params: { id: 'col_123' },
			url: new URL('http://localhost/workspaces/col_123/assistant')
		});
		fetchMock.mockReset();
	});

	it('updates one live activity row before replacing the streamed answer', async () => {
		installApi();
		const base = fetchMock.getMockImplementation()!;
		let stream: ReadableStreamDefaultController<Uint8Array>;
		let finished = false;
		fetchMock.mockImplementation((input, init) => {
			const path = requestPath(input);
			if (path.endsWith('/messages') && requestMethod(input, init) === 'POST')
				return jsonResponse({ task_id: 'task_live', status: 'accepted' });
			if (path.endsWith('/events')) return new Response(new ReadableStream({
				start(controller) { stream = controller; }
			}), { headers: { 'Content-Type': 'text/event-stream' } });
			if (finished && path.endsWith('/messages')) return jsonResponse({
				conversation: session, items: [message('answer', 'assistant', 'Saved answer.')]
			});
			if (path.endsWith('/tasks/task_live')) return jsonResponse({
				task_id: 'task_live', checkpoint_revision: 5, status: 'completed', final_message_id: 'answer'
			});
			return base(input, init);
		});
		await send('Read the methods.');
		await vi.waitFor(() => expect(stream).toBeDefined());
		await expect.element(browserPage.getByTestId('research-progress')).toBeVisible();
		expect(document.querySelector('.progress-spinner')).not.toBeNull();
		const emit = (event: string, sequence: number, fields: object) => stream.enqueue(
			new TextEncoder().encode(`event: ${event}\ndata: ${JSON.stringify({ task_id: 'task_live', sequence, ...fields })}\n\n`)
		);
		emit('operation.requested', 1, { operation_id: 'op_private', name: 'read_source' });
		const row = browserPage.getByTestId('live-activity-row');
		await expect.element(row).toHaveTextContent('Research action prepared');
		const node = row.element();
		emit('operation.started', 2, { operation_id: 'op_private' });
		emit('operation.completed', 3, { operation_id: 'op_private', summary: 'Read Methods' });
		emit('message.delta', 4, { message_id: 'answer', text: 'Partial answer.' });
		await expect.element(row).toHaveTextContent('Read Methods');
		await expect.element(browserPage.getByText('Partial answer.', { exact: true })).toBeVisible();
		expect(row.element()).toBe(node);
		expect(node.textContent).not.toContain('op_private');
		finished = true;
		emit('message.completed', 5, { message_id: 'answer' });
		stream!.close();
		await expect.element(browserPage.getByText('Saved answer.', { exact: true })).toBeVisible();
		await expect.element(row).not.toBeInTheDocument();
		expect(document.querySelector('.progress-spinner')).toBeNull();
	});

	it('restores the live activity row from a running Task checkpoint', async () => {
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		installApi();
		const base = fetchMock.getMockImplementation()!;
		let finished = false;
		let stream: ReadableStreamDefaultController<Uint8Array>;
		fetchMock.mockImplementation((input, init) => {
			const path = requestPath(input);
			if (path.endsWith('/messages')) return jsonResponse({
				conversation: { ...session, current_task_id: 'task_saved' },
				items: [message('question', 'user', 'Compare the papers.')]
			});
			if (path.endsWith('/tasks/task_saved')) return jsonResponse({
				task_id: 'task_saved', status: finished ? 'completed' : 'running', checkpoint_revision: 4
			});
			if (path.endsWith('/events')) return new Response(new ReadableStream({
				start(controller) {
					stream = controller;
					const snapshot = { task_id: 'task_saved', status: 'running', checkpoint_revision: 4,
						operations: [{ operation_id: 'op_saved', name: 'search_sources', status: 'succeeded', summary: 'Found two papers' }] };
					controller.enqueue(new TextEncoder().encode(`event: task.snapshot\ndata: ${JSON.stringify(snapshot)}\n\n`));
				}
			}), { headers: { 'Content-Type': 'text/event-stream' } });
			return base(input, init);
		});
		render(Conversation);
		const row = browserPage.getByTestId('live-activity-row');
		await expect.element(row).toHaveTextContent('Found two papers');
		await expect
			.element(browserPage.getByRole('button', { name: 'Check result', exact: true }))
			.not.toBeInTheDocument();
		const delta = { task_id: 'task_saved', message_id: 'answer', sequence: 1, text: 'Comparing the two papers.' };
		stream!.enqueue(new TextEncoder().encode(`event: message.delta\ndata: ${JSON.stringify(delta)}\n\n`));
		await expect.element(browserPage.getByText(delta.text, { exact: true })).toBeVisible();
		finished = true;
		stream!.close();
		await expect.element(row).not.toBeInTheDocument();
	});

	it('stops a response, ignores a late running acknowledgement, and accepts revised instructions', async () => {
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		const question = message('question', 'user', 'Compare the tensile tests.');
		const snapshot: TaskSnapshot = {
			task_id: 'response-one',
			checkpoint_revision: 1,
			started_at: createdAt,
			updated_at: createdAt,
			status: 'running',
			message_id: null,
			message_created_at: null,
			content: '',
			progress: { phase: 'model' },
			checkpoint_message_id: 'question',
			completion_reason: null,
			error_code: null,
			warnings: []
		};
		const trajectory = {
			items: [question],
			feedback: [],
			pending_approval: null,
			response: snapshot
		};
		installApi({
			trajectory,
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				pending_approval: null,
				error_code: null,
				messages: [
					message('revised', 'user', 'Compare only the 293 K tests.'),
					message('answer', 'assistant', 'Now comparing only the 293 K tests.')
				]
			}
		});
		const base = fetchMock.getMockImplementation()!;
		let updates: ReadableStreamDefaultController<Uint8Array>;
		let acknowledgeStop: (response: Response) => void;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			if (requestPath(input).endsWith('/events'))
				return Promise.resolve(
					new Response(
						new ReadableStream({
							start(controller) {
								updates = controller;
							}
						}),
						{ headers: { 'Content-Type': 'text/event-stream' } }
					)
				);
			if (requestPath(input).endsWith('/responses/response-one/stop'))
				return new Promise<Response>((resolve) => {
					acknowledgeStop = resolve;
				});
			return base(input, init);
		});
		render(Conversation);
		await expect.element(browserPage.getByRole('button', { name: 'Stop response' })).toBeEnabled();
		await browserPage.getByRole('button', { name: 'Stop response' }).click();
		await vi.waitFor(() => expect(acknowledgeStop).toBeDefined());
		trajectory.response = {
			...snapshot,
			status: 'cancelled',
			error_code: 'user_cancelled',
			stop_requested: true
		};
		updates!.enqueue(
			new TextEncoder().encode(`event: trajectory\ndata: ${JSON.stringify(trajectory)}\n\n`)
		);
		updates!.close();
		await expect.element(browserPage.getByText(/Stopped\. Saved research results/)).toBeVisible();
		acknowledgeStop!(jsonResponse({ ...snapshot, stop_requested: true }));
		const composer = browserPage.getByRole('textbox', { name: 'Message', exact: true });
		await expect.element(composer).toBeEnabled();
		await send('Compare only the 293 K tests.', composer);
		await expect
			.element(browserPage.getByText('Now comparing only the 293 K tests.'))
			.toBeVisible();
		await expect
			.element(browserPage.getByRole('log').getByText(question.content, { exact: true }))
			.toBeVisible();
	});

	it.each([
		[false, 'approved'],
		[false, 'rejected'],
		[true, 'approved'],
		[true, 'rejected']
	] as const)(
		'recovers embedded=%s saved %s decision after a model failure',
		async (embedded, decision) => {
			const call = pendingCall();
			const request = message('request', 'assistant', '', {
				tool_calls: [
					{
						tool_call_id: call.tool_call_id,
						name: call.name,
						arguments: call.arguments,
						position: 0
					}
				]
			});
			const question = message('question', 'user', 'Save the reviewed research objective.');
			const initial = { feedback: [], items: [question, request], pending_approval: call };
			const savedCall = {
				...call,
				status: decision,
				decision_user_id: 'researcher_1',
				decision_arguments_digest: call.arguments_digest,
				decided_at: createdAt
			};
			const recovery = {
				feedback: [],
				items: [question, request],
				pending_approval: null,
				retryable_decision: savedCall,
				running: false,
				response: {
					task_id: 'saved-decision',
					checkpoint_revision: 1,
					started_at: createdAt,
					updated_at: createdAt,
					status: 'approval_required',
					message_id: null,
					message_created_at: null,
					content: '',
					progress: { phase: 'terminal' },
					checkpoint_message_id: null,
					completion_reason: null,
					error_code: null,
					warnings: [],
					model_connection_id: 'lab-a',
					model_connection_name: 'Lab A'
				}
			};
			localStorage.setItem(
				`lens.chatSession.researcher_1:col_123${embedded ? ':documents' : ''}`,
				session.conversation_id
			);
			installApi({ trajectory: initial });
			const original = fetchMock.getMockImplementation()!;
			let saved = false;
			let restored = false;
			const decisions: unknown[] = [];
			let finishRetry!: (response: Response) => void;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				if (requestPath(input).endsWith('/decision') && requestMethod(input, init) === 'POST') {
					decisions.push(requestBody(input, init));
					if (!restored) {
						saved = true;
						return Promise.resolve(
							jsonResponse(
								{ code: 'model_connection_key_unavailable' },
								200205,
								'The selected model connection is unavailable.'
							)
						);
					}
					return new Promise<Response>((resolve) => {
						finishRetry = resolve;
					});
				}
				if (
					saved &&
					requestPath(input).endsWith('/messages') &&
					requestMethod(input, init) === 'GET'
				)
					return Promise.resolve(jsonResponse(recovery));
				return original(input, init);
			});
			let view = render(Conversation, { embedded });
			await browserPage
				.getByRole('button', {
					name: decision === 'approved' ? 'Approve and create' : 'Reject',
					exact: true
				})
				.click();
			const label = decision === 'approved' ? 'Retry approved action' : 'Continue after rejection';
			await expect
				.element(browserPage.getByRole('button', { name: label, exact: true }))
				.toBeVisible();
			await expect
				.element(browserPage.getByRole('button', { name: 'Approve and create', exact: true }))
				.not.toBeInTheDocument();
			await expect
				.element(browserPage.getByRole('button', { name: 'Send', exact: true }))
				.toBeDisabled();
			await view.unmount();
			view = render(Conversation, { embedded });
			const retry = browserPage.getByRole('button', { name: label, exact: true });
			await expect.element(retry).toBeVisible();
			expect(decisions).toHaveLength(1); // Reload and GET observation never retry.
			await browserPage.getByTitle('Model', { exact: true }).click();
			await browserPage.getByRole('button', { name: 'Lab B', exact: true }).click();
			restored = true;
			await retry.click();
			await expect.element(retry).toBeDisabled();
			expect(decisions).toEqual([
				{ decision, arguments_digest: call.arguments_digest },
				{ decision, arguments_digest: call.arguments_digest }
			]); // No model selection and no new approval on the recovery request.
			const result: ChatToolResult =
				decision === 'approved'
					? baseToolResult(call.tool_call_id)
					: {
							...baseToolResult(call.tool_call_id),
							status: 'failed',
							error_code: 'user_rejected',
							error_message: 'The action was rejected.'
						};
			finishRetry(
				jsonResponse({
					status: 'completed',
					completion_reason: 'model_answer',
					warnings: [],
					pending_approval: null,
					messages: [
						message('result', 'tool', '', { tool_call_id: call.tool_call_id, tool_result: result }),
						message('answer', 'assistant', 'The saved decision has been handled.')
					]
				})
			);
			await expect
				.element(browserPage.getByText('The saved decision has been handled.', { exact: true }))
				.toBeVisible();
			await expect.element(browserPage.getByTestId('decision-recovery')).not.toBeInTheDocument();
			await expect
				.element(browserPage.getByRole('button', { name: 'Send', exact: true }))
				.toBeDisabled(); // Composer is empty, but it is available again.
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
		}
	);

	it.each([false, true])('model selection in embedded=%s sends one chosen ID', async (embedded) => {
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [],
				pending_approval: null,
				error_code: null
			}
		});
		render(Conversation, { embedded });
		const picker = browserPage.getByTitle('Model', { exact: true });
		await expect.element(picker).toHaveTextContent('Lab A');
		const actions = document.querySelector('.composer-actions')!;
		expect(actions.firstElementChild).toBe(document.querySelector('.model-picker'));
		expect(actions.lastElementChild).toContainElement(
			browserPage.getByRole('button', { name: 'Send', exact: true }).element()
		);
		await picker.click();
		await expect
			.element(browserPage.getByRole('button', { name: 'Lab A', exact: true }))
			.toHaveAttribute('aria-pressed', 'true');
		expect(document.querySelector('.model-picker')?.textContent).not.toMatch(/model-a|model-b/);
		await browserPage.getByRole('button', { name: 'Lab B', exact: true }).click();
		await expect.element(picker).toHaveTextContent('Lab B');
		expect(document.querySelector('.model-picker')).not.toHaveAttribute('open');
		await expect.element(picker).toHaveFocus();
		const composer = browserPage.getByLabelText('Message', { exact: true });
		await expect.element(composer).toBeEnabled();
		await send('Compare the supplied evidence.', composer);
		await expect
			.poll(
				() =>
					fetchMock.mock.calls.filter(
						([input, init]) =>
							requestPath(input).endsWith('/messages') && requestMethod(input, init) === 'POST'
					).length
			)
			.toBe(1);
		const sent = fetchMock.mock.calls.find(
			([input, init]) =>
				requestPath(input).endsWith('/messages') && requestMethod(input, init) === 'POST'
		);
		expect(JSON.parse(String(sent?.[1]?.body)).model_connection_id).toBe('lab-b');
	});

	it('shows an empty directory only inside the picker', async () => {
		modelDirectoryItems = [];
		installApi();
		render(Conversation);
		const picker = browserPage.getByTitle('Model', { exact: true });
		await picker.click();
		await expect
			.element(browserPage.getByRole('group', { name: 'Model' }))
			.toHaveTextContent('No models configured.');
		await expect
			.element(browserPage.getByRole('button', { name: 'Send', exact: true }))
			.toBeDisabled();
		await expect
			.element(
				browserPage.getByRole('button', {
					name: 'What does this workspace contain?',
					exact: true
				})
			)
			.toBeDisabled();
		expect(
			fetchMock.mock.calls.some(
				([input, init]) =>
					requestMethod(input, init) === 'POST' && requestPath(input).endsWith('/messages')
			)
		).toBe(false);
	});

	it('uses the existing error area if the directory request fails', async () => {
		modelDirectoryStatus = 200205;
		installApi();
		render(Conversation);
		await expect
			.element(browserPage.getByRole('alert'))
			.toHaveTextContent('Service temporarily unavailable.');
		await expect
			.element(browserPage.getByRole('button', { name: 'Send', exact: true }))
			.toBeDisabled();
		expect(document.querySelector('.model-picker-refresh')).toBeNull();
	});

	it.each([false, true])(
		'reports a failed selected model at send time in embedded=%s',
		async (embedded) => {
			installApi();
			const fallback = fetchMock.getMockImplementation()!;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				if (requestPath(input).endsWith('/messages') && requestMethod(input, init) === 'POST') {
					return Promise.resolve(
						new Response(
							'event: error\ndata: {"code":"model_unavailable","message":"The model service is temporarily unavailable. Please try again later."}\n\n',
							{ headers: { 'Content-Type': 'text/event-stream' } }
						)
					);
				}
				return fallback(input, init);
			});
			render(Conversation, { embedded });
			const picker = browserPage.getByTitle('Model', { exact: true });
			await expect.element(picker).toHaveTextContent('Lab A');
			await picker.click();
			await browserPage.getByRole('button', { name: 'Lab B', exact: true }).click();
			const composer = browserPage.getByLabelText('Message', { exact: true });
			await send('Compare the supplied evidence.', composer);
			await expect
				.element(browserPage.getByRole('alert'))
				.toHaveTextContent(
					'The model service is temporarily unavailable. Contact an administrator or try again later.'
				);
			await expect.element(picker).toHaveTextContent('Lab B');
			await expect.element(composer).toHaveValue('Compare the supplied evidence.');
			const posts = fetchMock.mock.calls.filter(
				([input, init]) =>
					requestPath(input).endsWith('/messages') && requestMethod(input, init) === 'POST'
			);
			expect(posts).toHaveLength(1);
			expect(requestBody(posts[0][0], posts[0][1]).model_connection_id).toBe('lab-b');
			expect(modelDirectoryRequests).toBe(1);
		}
	);

	it('supports keyboard selection, Escape and outside dismissal', async () => {
		installApi();
		const composer = await renderReady();
		const picker = browserPage.getByTitle('Model', { exact: true });
		await expect.element(picker).toHaveTextContent('Lab A');
		await userEvent.click(picker);
		await userEvent.keyboard('{Escape}');
		expect(document.querySelector('.model-picker')).not.toHaveAttribute('open');
		await expect.element(picker).toHaveFocus();
		await userEvent.keyboard('{Enter}{Tab}{Tab}{Enter}');
		await expect.element(picker).toHaveTextContent('Lab B');
		await expect.element(picker).toHaveFocus();
		await picker.click();
		await composer.click();
		expect(document.querySelector('.model-picker')).not.toHaveAttribute('open');
	});

	it.each([false, true])(
		'fits long names above a narrow composer in embedded=%s',
		async (embedded) => {
			const longName = 'Research comparison service with a long configured name';
			modelDirectoryItems[0].display_name = longName;
			await browserPage.viewport(390, 844);
			try {
				installApi();
				render(Conversation, { embedded });
				const picker = browserPage.getByTitle('Model', { exact: true });
				await expect.element(picker).toHaveTextContent(longName);
				await picker.click();
				const shell = document.querySelector('.composer-shell')!.getBoundingClientRect();
				const menu = document.querySelector('.model-picker-menu')!.getBoundingClientRect();
				expect(menu.left).toBeGreaterThanOrEqual(shell.left);
				expect(menu.right).toBeLessThanOrEqual(shell.right);
				expect(menu.bottom).toBeLessThan(shell.top);
				expect(document.querySelector('.composer-toolbar')!.scrollWidth).toBeLessThanOrEqual(
					Math.ceil(shell.width)
				);
			} finally {
				await browserPage.viewport(1280, 720);
			}
		}
	);

	it('changing the selection during generation preserves the active request', async () => {
		installApi();
		const fallback = fetchMock.getMockImplementation()!;
		const snapshot: TaskSnapshot = {
			task_id: 'active-answer',
			checkpoint_revision: 1,
			started_at: createdAt,
			updated_at: createdAt,
			status: 'running',
			message_id: 'active-message',
			message_created_at: createdAt,
			content: '',
			progress: { phase: 'responding' },
			checkpoint_message_id: null,
			completion_reason: null,
			error_code: null,
			warnings: [],
			model_connection_id: 'lab-a',
			model_connection_name: 'Lab A'
		};
		let output!: ReadableStreamDefaultController<Uint8Array>;
		const event = (name: string, data: unknown) =>
			new TextEncoder().encode(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`);
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			if (requestPath(input).endsWith('/messages') && requestMethod(input, init) === 'POST') {
				return Promise.resolve(
					new Response(
						new ReadableStream({
							start(controller) {
								output = controller;
								controller.enqueue(event('snapshot', snapshot));
							}
						}),
						{ headers: { 'Content-Type': 'text/event-stream' } }
					)
				);
			}
			return fallback(input, init);
		});
		await send('Compare the supplied evidence.');
		await browserPage.getByTitle('Model', { exact: true }).click();
		await browserPage.getByRole('button', { name: 'Lab B', exact: true }).click();
		await expect
			.element(browserPage.getByTitle('Model', { exact: true }))
			.toHaveTextContent('Lab B');
		const posts = fetchMock.mock.calls.filter(
			([input, init]) =>
				requestPath(input).endsWith('/messages') && requestMethod(input, init) === 'POST'
		);
		expect(posts).toHaveLength(1);
		expect(requestBody(posts[0][0], posts[0][1]).model_connection_id).toBe('lab-a');
		expect(posts[0][1]?.signal?.aborted).toBe(false);
		output.enqueue(
			event('turn', {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				pending_approval: null,
				messages: []
			})
		);
		output.close();
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
		expect(document.querySelector('.model-connection-next')).toBeNull();
		expect(document.querySelector('.model-connection-used')).toBeNull();
	});

	it('uses the current Workspace name as metadata arrives and keeps empty conversations unframed', async () => {
		installApi();
		await renderReady();
		await expect
			.element(browserPage.getByRole('link', { name: 'Untitled workspace', exact: true }))
			.toHaveAttribute('href', '/workspaces/col_123');
		expect(document.querySelector('.conversation-header')).toBeNull();
		workspaces.set([
			{
				workspace_id: 'col_other',
				name: 'Other research',
				description: null,
				status: 'uploaded',
				paper_count: 0,
				created_at: '2026-10-01T00:00:00Z',
				updated_at: '2026-10-01T00:00:00Z',
				documents: []
			},
			{
				workspace_id: 'col_123',
				name: '316L LPBF comparison',
				description: null,
				status: 'uploaded',
				paper_count: 0,
				created_at: '2026-10-01T00:00:00Z',
				updated_at: '2026-10-01T00:00:00Z',
				documents: []
			}
		]);
		await expect
			.element(browserPage.getByRole('link', { name: '316L LPBF comparison', exact: true }))
			.toHaveAttribute('href', '/workspaces/col_123');
		workspaces.update((items) =>
			items.map((item) =>
				item.workspace_id === 'col_123' ? { ...item, name: 'Renamed study' } : item
			)
		);
		await expect
			.element(browserPage.getByRole('link', { name: 'Renamed study', exact: true }))
			.toBeVisible();
	});

	it('executes slash commands locally instead of sending them as research text', async () => {
		installApi();
		const composer = await renderReady();
		await composer.fill('/sta');
		await expect.element(browserPage.getByTestId('slash-command-menu')).toBeVisible();
		await userEvent.keyboard('{Enter}');
		await expect.element(composer).toHaveValue('/status');
		await userEvent.keyboard('{Enter}');
		await expect.element(composer).toHaveValue('');
		await composer.fill('/missing');
		await userEvent.keyboard('{Enter}');
		await expect
			.element(browserPage.getByRole('alert'))
			.toHaveTextContent('Unknown local command /missing');
		expect(
			fetchMock.mock.calls.some(
				([input, init]) =>
					requestPath(input).endsWith('/messages') && requestMethod(input, init) === 'POST'
			)
		).toBe(false);
	});

	it('prefills the exact Finding review without submitting or replacing researcher edits', async () => {
		installApi();
		setPage({
			params: { id: 'col_123' },
			url: new URL(
				'http://localhost/workspaces/col_123/assistant?objective_id=obj_1&review_finding_id=finding-1'
			)
		});
		const composer = await renderReady();
		await expect
			.element(composer)
			.toHaveValue(expect.stringContaining('Finding finding-1 for Objective obj_1'));
		expect(
			fetchMock.mock.calls.some(([input]) => requestPath(input).endsWith('/messages/stream'))
		).toBe(false);
		await composer.fill('Please only check the test conditions first.');
		workspaces.set([
			{
				workspace_id: 'col_123',
				name: 'Updated title',
				description: null,
				status: 'uploaded',
				paper_count: 0,
				created_at: '2026-10-01T00:00:00Z',
				updated_at: '2026-10-01T00:00:00Z',
				documents: []
			}
		]);
		await expect.element(composer).toHaveValue('Please only check the test conditions first.');
	});

	it.each([true, false])(
		'keeps received text through a failed stream and failed recovery read, then resumes once (snapshot=%s)',
		async (withSnapshot) => {
			installApi();
			const fallback = fetchMock.getMockImplementation()!;
			const question = message('question-1', 'user', 'Compare matched LPBF tensile conditions');
			const partial = 'Match test temperature, specimen orientation, and heat treatment.';
			const snapshot: TaskSnapshot = {
				task_id: 'response-1',
				checkpoint_revision: 1,
				started_at: createdAt,
				updated_at: createdAt,
				status: 'running',
				message_id: 'answer-1',
				message_created_at: createdAt,
				content: '',
				progress: { phase: 'responding' },
				checkpoint_message_id: question.message_id,
				completion_reason: null,
				error_code: null,
				warnings: []
			};
			const trajectory: TaskState = {
				items: [question],
				feedback: [],
				pending_approval: null,
				branches: [],
				branch_draft: null,
				running: true,
				response: withSnapshot ? snapshot : undefined
			};
			let offline = false;
			let recovering = false;
			let posts = 0;
			let output!: ReadableStreamDefaultController<Uint8Array>;
			const event = (name: string, data: unknown) =>
				new TextEncoder().encode(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`);
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				const path = requestPath(input);
				if (path.endsWith('/messages') && requestMethod(input, init) === 'POST') {
					posts++;
					return Promise.resolve(
						new Response(
							new ReadableStream({
								start(controller) {
									output = controller;
									controller.enqueue(event('trajectory', trajectory));
									controller.enqueue(event('text_delta', { content: partial }));
								}
							}),
							{ headers: { 'Content-Type': 'text/event-stream' } }
						)
					);
				}
				if (offline) return Promise.reject(new TypeError('Network unavailable'));
				if (recovering && path.endsWith('/messages')) {
					return Promise.resolve(
						jsonResponse({
							...trajectory,
							response: { ...snapshot, checkpoint_revision: 2, content: partial }
						})
					);
				}
				if (path.endsWith('/events')) {
					return Promise.resolve(
						new Response(
							event('trajectory', {
								...trajectory,
								running: false,
								items: [
									question,
									message('answer-1', 'assistant', partial + ' Keep mismatches explicit.')
								],
								response: {
									...snapshot,
									checkpoint_revision: 3,
									status: 'completed',
									message_id: null,
									content: ''
								}
							}),
							{ headers: { 'Content-Type': 'text/event-stream' } }
						)
					);
				}
				return fallback(input, init);
			});
			await send(question.content);
			const answer = browserPage.getByTestId('assistant-message');
			await expect.element(answer).toHaveTextContent(partial);
			offline = true;
			output.error(new TypeError('Connection lost'));
			await expect
				.element(browserPage.getByTestId('research-recovery'))
				.toHaveTextContent('Connection lost.');
			expect(document.querySelectorAll('[role="alert"]')).toHaveLength(1);
			expect(document.querySelectorAll('[data-testid="research-recovery"]')).toHaveLength(1);
			await expect.element(answer).toHaveTextContent(partial);
			offline = false;
			recovering = true;
			await browserPage.getByRole('button', { name: 'Check result', exact: true }).click();
			await expect.element(answer).toHaveTextContent('Keep mismatches explicit.');
			await expect.element(answer).toHaveAttribute('data-message-id', 'answer-1');
			await expect.element(browserPage.getByRole('alert')).not.toBeInTheDocument();
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			expect(posts).toBe(1);
		}
	);

	for (const embedded of [false, true]) {
		it(`starts another session during generation and recovers the original (embedded=${embedded})`, async () => {
			let created = 0;
			let controller: ReadableStreamDefaultController<Uint8Array>;
			let originalSignal: AbortSignal | null | undefined;
			let completed = false;
			const originalQuestion = message('question-a', 'user', 'Compare the heat treatments');
			const originalAnswer = message('answer-a', 'assistant', 'Original research completed');
			const source = {
				resource_ref: {
					resource_type: 'source' as const,
					resource_id: 'doc_1:methods',
					href: null
				},
				workspace_id: 'col_123',
				document_id: 'doc_1',
				document_title: 'LPBF study',
				source_kind: 'text_window',
				source_ref: 'methods',
				page: 3,
				quote: 'Samples were heat treated at 1040 C.',
				heading_path: 'Methods',
				quote_truncated: false
			};
			sessionStorage.setItem(
				'lens.chatSourceContext.researcher_1:col_123',
				JSON.stringify({ contexts: [source] })
			);
			const submitted: string[] = [];
			fetchMock.mockImplementation(async (input: string | URL | Request, init?: RequestInit) => {
				const path = requestPath(input);
				const method = requestMethod(input, init);
				if (path === '/api/v1/conversations' && method === 'GET') {
					return jsonResponse({
						items: Array.from({ length: created }, (_, index) => ({
							...session,
							conversation_id: `chat_${index + 1}`,
							title: index === 0 ? originalQuestion.content : 'Check specimen counts',
							status: index === 0 && !completed ? 'running' : 'idle'
						})).reverse(),
						limit: 12,
						offset: 0
					});
				}
				if (path === '/api/v1/conversations' && method === 'POST') {
					return jsonResponse(
						{ ...session, conversation_id: `chat_${++created}` },
						200,
						'Request failed.'
					);
				}
				const id = path.split('/')[4];
				if (!path.endsWith('/messages')) return jsonResponse({ ...session, conversation_id: id });
				if (method === 'GET') {
					return jsonResponse({
						items: completed ? [originalQuestion, originalAnswer] : [],
						running: !completed,
						pending_approval: null,
						feedback: []
					});
				}
				submitted.push(id);
				if (id === 'chat_1') {
					originalQuestion.content = requestBody(input, init).message;
					originalQuestion.source_contexts = [source];
					originalSignal = init?.signal;
					return new Response(
						new ReadableStream({
							start(value) {
								controller = value;
							}
						}),
						{
							headers: { 'Content-Type': 'text/event-stream' }
						}
					);
				}
				expect(requestBody(input, init)).not.toHaveProperty('source_contexts');
				return streamResponse({
					status: 'completed',
					completion_reason: 'model_answer',
					warnings: [],
					messages: [
						message('question-b', 'user', 'Check specimen counts', { conversation_id: id }),
						message('answer-b', 'assistant', 'Second research completed', { conversation_id: id })
					],
					pending_approval: null,
					error_code: null
				});
			});
			const view = render(Conversation, { embedded });
			const composer = browserPage.getByRole('textbox', { name: 'Message', exact: true });
			const newSession = browserPage.getByRole('button', { name: 'New session', exact: true });
			await expect.element(composer).toBeEnabled();
			await send(originalQuestion.content, composer);
			await expect.element(newSession).toBeDisabled();
			await vi.waitFor(() => expect(controller).toBeDefined());
			controller!.enqueue(
				new TextEncoder().encode(
					'event: progress\ndata: {"phase":"reading","cycle_index":1,"elapsed_ms":1}\n\n'
				)
			);
			await expect.element(newSession).toBeEnabled();
			await view.rerender({ sourceContextVersion: 1 });
			await expect
				.element(browserPage.getByTestId('pending-source-attachments'))
				.not.toBeInTheDocument();
			expect(
				JSON.parse(sessionStorage.getItem('lens.chatSourceContext.researcher_1:col_123')!)
			).toMatchObject({
				contexts: [source],
				submission: { conversation_id: 'chat_1' }
			});
			await newSession.click();
			await expect.element(composer).toBeEnabled();
			expect(created).toBe(2);
			expect(originalSignal?.aborted).toBe(true);
			await expect
				.element(browserPage.getByTestId('pending-source-context'))
				.not.toBeInTheDocument();
			await send('Check specimen counts', composer);
			await expect.element(browserPage.getByText('Second research completed')).toBeVisible();
			if (embedded) await browserPage.getByRole('button', { name: 'Conversation history' }).click();
			else if (window.innerWidth <= 820)
				await browserPage.getByRole('button', { name: 'Show history' }).click();
			await browserPage.getByRole('button', { name: /Compare the heat treatments/ }).click();
			await expect.element(composer).toBeDisabled();
			await expect.element(newSession).toBeEnabled();
			await expect
				.element(browserPage.getByTestId('pending-source-attachments'))
				.not.toBeInTheDocument();
			completed = true;
			await expect.element(browserPage.getByText('Original research completed')).toBeVisible();
			await expect.element(composer).toBeEnabled();
			await expect
				.element(browserPage.getByTestId('pending-source-context'))
				.not.toBeInTheDocument();
			expect(sessionStorage.getItem('lens.chatSourceContext.researcher_1:col_123')).toBeNull();
			expect(submitted).toEqual(['chat_1', 'chat_2']);
			expect(document.querySelector('[role="alert"]')).toBeNull();
		});
	}

	it('uses the saved question as the compact title and preserves the Objective link', async () => {
		const question = 'Compare the heat-treatment conditions across these LPBF papers';
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		setPage({
			params: { id: 'col_123' },
			url: new URL('http://localhost/workspaces/col_123/assistant?objective_id=obj_1')
		});
		installApi({
			trajectory: {
				feedback: [],
				items: [message('question', 'user', question)],
				pending_approval: null
			}
		});
		await renderReady();
		await expect
			.element(browserPage.getByRole('heading', { name: question, exact: true }))
			.toBeVisible();
		await expect
			.element(browserPage.getByRole('heading', { name: 'Conversation', exact: true }))
			.toBeVisible();
		await expect
			.element(browserPage.getByRole('link', { name: 'Open selected objective', exact: true }))
			.toHaveAttribute('href', '/workspaces/col_123/objectives/obj_1');
		expect(document.querySelector('.conversation-header')?.textContent).not.toContain(
			'Research Agent'
		);
	});

	it.each([null, 'New conversation'])(
		'restores server history titles and the selected session with cached title %s',
		async (cachedTitle) => {
			const oldSession = { ...session, conversation_id: 'chat_old' };
			const newSession = { ...session, conversation_id: 'chat_new', status: 'idle' };
			const question = 'Compare LPBF tensile conditions';
			const oldQuestion = message('old-question', 'user', question, {
				conversation_id: oldSession.conversation_id
			});
			if (cachedTitle) {
				localStorage.setItem(
					'lens.chatSessionHistory.researcher_1:col_123',
					JSON.stringify([{ ...oldSession, title: cachedTitle }])
				);
			}
			fetchMock.mockImplementation(async (input: string | URL | Request, init?: RequestInit) => {
				const path = requestPath(input);
				const method = requestMethod(input, init);
				if (path === '/api/v1/conversations' && method === 'GET') {
					return jsonResponse({
						items: [
							{ ...oldSession, title: question, status: 'idle' },
							{ ...newSession, title: null }
						],
						limit: 12,
						offset: 0
					});
				}
				if (path === '/api/v1/conversations' && method === 'POST') {
					return jsonResponse(newSession, 200, 'Request failed.');
				}
				if (path === `/api/v1/conversations/${oldSession.conversation_id}` && method === 'GET') {
					return jsonResponse({
						...oldSession,
						title: question,
						status: 'idle'
					});
				}
				if (
					path === `/api/v1/conversations/${oldSession.conversation_id}/messages` &&
					method === 'GET'
				) {
					return jsonResponse({
						items: [oldQuestion],
						feedback: [],
						pending_approval: null,
						running: false
					});
				}
				return jsonResponse({}, 200000, `Unexpected ${method} ${path}`);
			});

			await renderReady();
			if (window.innerWidth <= 820) {
				await browserPage.getByRole('button', { name: 'Show history', exact: true }).click();
			}
			const oldConversation = browserPage.getByRole('button', { name: new RegExp(question) });
			await expect.element(oldConversation).toBeVisible();
			expect(
				fetchMock.mock.calls.filter(([input]) => requestPath(input).endsWith('/messages'))
			).toHaveLength(0);
			await oldConversation.click();
			await expect.element(browserPage.getByTestId('user-message')).toHaveTextContent(question);
			expect(localStorage.getItem('lens.chatSession.researcher_1:col_123')).toBe(
				oldSession.conversation_id
			);
			expect(
				fetchMock.mock.calls.filter(([input, init]) => requestMethod(input, init) === 'POST')
			).toHaveLength(1);
			expect(
				fetchMock.mock.calls.some(
					([input, requestInit]) =>
						requestPath(input) === `/api/v1/conversations/${oldSession.conversation_id}/messages` &&
						requestMethod(input, requestInit) === 'GET'
				)
			).toBe(true);
		}
	);

	it.each([false, true])(
		'shows the generated title after the first answer and reload (embedded=%s)',
		async (embedded) => {
			let title: string | null = null;
			const generatedTitle = 'IN718 process and ductility';
			let completed = false;
			let titleReads = 0;
			const question = message(
				'title-question',
				'user',
				'How should we compare IN718 process parameters and elongation?'
			);
			const answer = message(
				'title-answer',
				'assistant',
				'Check density and tensile conditions separately.'
			);
			installApi({
				trajectory: { items: [question, answer], feedback: [], pending_approval: null },
				messageTurn: {
					status: 'completed',
					completion_reason: 'model_answer',
					warnings: [],
					messages: [question, answer],
					pending_approval: null,
					error_code: null
				}
			});
			const original = fetchMock.getMockImplementation()!;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				const path = requestPath(input);
				const method = requestMethod(input, init);
				if (path === '/api/v1/conversations' && method === 'GET')
					return Promise.resolve(
						jsonResponse({ items: [{ ...session, title }], limit: 10, offset: 0 })
					);
				if (path === '/api/v1/conversations/chat_1' && method === 'GET') {
					if (completed && ++titleReads >= 2) title = generatedTitle;
					return Promise.resolve(jsonResponse({ ...session, title }));
				}
				if (path.endsWith('/messages') && method === 'POST') completed = true;
				return original(input, init);
			});
			let view = render(Conversation, { embedded });
			const composer = browserPage.getByLabelText('Message', { exact: true });
			await expect.element(composer).toBeEnabled();
			await send(question.content, composer);
			await vi.waitFor(
				() =>
					expect(
						document.querySelector(
							embedded ? '.embedded-toolbar > span[title]' : '.conversation-header h2'
						)?.textContent
					).toContain(generatedTitle),
				{ timeout: 5000 }
			);
			if (embedded)
				await browserPage
					.getByRole('button', { name: 'Conversation history', exact: true })
					.click();
			else if (window.innerWidth <= 820)
				await browserPage.getByRole('button', { name: 'Show history', exact: true }).click();
			await expect
				.element(browserPage.getByRole('button', { name: /IN718 process and ductility/ }).first())
				.toBeVisible();
			await view.unmount();
			localStorage.removeItem('lens.chatSessionHistory.researcher_1:col_123');
			view = render(Conversation, { embedded });
			await expect.element(composer).toBeEnabled();
			await vi.waitFor(() =>
				expect(
					document.querySelector(
						embedded ? '.embedded-toolbar > span[title]' : '.conversation-header h2'
					)?.textContent
				).toContain(generatedTitle)
			);
		}
	);

	it.each([false, true])(
		'renames, reloads and continues a conversation without losing its title (embedded=%s)',
		async (embedded) => {
			const saved = { ...session, title: null as string | null, is_pinned: false };
			const question = {
				message_id: 'msg_title',
				conversation_id: session.conversation_id,
				role: 'user' as const,
				content: 'Original research question',
				created_at: createdAt,
				tool_call_id: null,
				tool_calls: [],
				tool_result: null,
				source_contexts: []
			};
			installApi({
				trajectory: { items: [question], feedback: [], pending_approval: null },
				messageTurn: {
					status: 'completed',
					completion_reason: 'model_answer',
					warnings: [],
					messages: [question],
					pending_approval: null,
					error_code: null
				}
			});
			const original = fetchMock.getMockImplementation()!;
			let fail = true;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				const path = requestPath(input);
				const method = requestMethod(input, init);
				if (path.endsWith('/chat_1/title')) {
					expect(method).toBe('PUT');
					if (fail) return Promise.resolve(jsonResponse({}, 200000, 'Save unavailable'));
					saved.title = JSON.parse(String(init?.body)).title;
					return Promise.resolve(jsonResponse(saved));
				}
				if (path === '/api/v1/conversations' && method === 'GET')
					return Promise.resolve(
						jsonResponse({
							items: [{ ...saved, title: saved.title || question.content }],
							limit: 10,
							offset: 0
						})
					);
				if (path === '/api/v1/conversations/chat_1' && method === 'GET')
					return Promise.resolve(jsonResponse(saved));
				return original(input, init);
			});
			let view = render(Conversation, { embedded });
			const openHistory = async () => {
				await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
				if (embedded)
					await browserPage
						.getByRole('button', { name: 'Conversation history', exact: true })
						.click();
				else if (window.innerWidth <= 820)
					await browserPage.getByRole('button', { name: 'Show history', exact: true }).click();
			};
			await openHistory();
			await browserPage.getByRole('button', { name: 'Rename conversation', exact: true }).click();
			const input = browserPage.getByLabelText('Conversation title', { exact: true });
			await input.fill(' ');
			await expect
				.element(browserPage.getByRole('button', { name: 'Save', exact: true }))
				.toBeDisabled();
			await input.fill('x'.repeat(161));
			await expect
				.element(browserPage.getByRole('button', { name: 'Save', exact: true }))
				.toBeDisabled();
			await input.fill('Cancelled title');
			await browserPage.getByRole('button', { name: 'Cancel', exact: true }).click();
			expect(saved.title).toBeNull();
			await browserPage.getByRole('button', { name: 'Rename conversation', exact: true }).click();
			await input.fill('IN718 ductility comparison');
			await browserPage.getByRole('button', { name: 'Save', exact: true }).click();
			await expect
				.element(
					browserPage.getByRole('alert').filter({ hasText: 'The request could not be completed' })
				)
				.toBeInTheDocument();
			await expect.element(input).toHaveValue('IN718 ductility comparison');
			fail = false;
			await browserPage.getByRole('button', { name: 'Save', exact: true }).click();
			await vi.waitFor(() =>
				expect(document.querySelector('dialog')?.hasAttribute('open')).toBe(false)
			);
			expect(saved.title).toBe('IN718 ductility comparison');
			await view.unmount();
			localStorage.removeItem('lens.chatSessionHistory.researcher_1:col_123');
			view = render(Conversation, { embedded });
			await openHistory();
			await expect
				.element(browserPage.getByRole('button', { name: /IN718 ductility comparison/ }).first())
				.toBeInTheDocument();
			await browserPage.getByLabelText('Message', { exact: true }).fill('Continue comparison');
			await browserPage.getByRole('button', { name: 'Send', exact: true }).click();
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			await vi.waitFor(() =>
				expect(
					JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!)[0].title
				).toBe('IN718 ductility comparison')
			);
		}
	);

	it.each([false, true])(
		'pins and unpins history without switching the conversation (embedded=%s)',
		async (embedded) => {
			const old = {
				...session,
				conversation_id: 'chat_old',
				title: 'Compare LPBF conditions',
				updated_at: '2026-08-19T07:00:00+00:00',
				is_pinned: false
			};
			installApi();
			const original = fetchMock.getMockImplementation()!;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				const path = requestPath(input);
				if (path === '/api/v1/conversations' && requestMethod(input, init) === 'GET') {
					return Promise.resolve(
						jsonResponse({
							items: old.is_pinned ? [old, session] : [session, old],
							limit: 12,
							offset: 0
						})
					);
				}
				if (path === '/api/v1/conversations/chat_old/pin') {
					expect(requestMethod(input, init)).toBe('PUT');
					old.is_pinned = JSON.parse(String(init?.body)).is_pinned;
					return Promise.resolve(jsonResponse(old));
				}
				return original(input, init);
			});
			const view = render(Conversation, { embedded });
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			if (embedded)
				await browserPage
					.getByRole('button', { name: 'Conversation history', exact: true })
					.click();
			else if (window.innerWidth <= 820)
				await browserPage.getByRole('button', { name: 'Show history', exact: true }).click();
			const row = () =>
				Array.from(
					document.querySelectorAll(embedded ? '.embedded-history-item' : '.history-item')
				).find((element) => element.textContent?.includes(old.title))!;
			await vi.waitFor(() => expect(row()).toBeDefined());
			await userEvent.click(row().querySelector('button[aria-label="Pin conversation"]')!);
			await vi.waitFor(() =>
				expect(row().querySelector('button[aria-label="Unpin conversation"]')).not.toBeNull()
			);
			const readCache = () =>
				JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!);
			expect(readCache()[0]).toMatchObject({ conversation_id: 'chat_old', is_pinned: true });
			expect(
				localStorage.getItem(`lens.chatSession.researcher_1:col_123${embedded ? ':documents' : ''}`)
			).toBe('chat_1');
			// Reload from the server with an empty presentation cache, as on a second browser.
			await view.unmount();
			localStorage.removeItem('lens.chatSessionHistory.researcher_1:col_123');
			render(Conversation, { embedded });
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			if (embedded)
				await browserPage
					.getByRole('button', { name: 'Conversation history', exact: true })
					.click();
			else if (window.innerWidth <= 820)
				await browserPage.getByRole('button', { name: 'Show history', exact: true }).click();
			await vi.waitFor(() =>
				expect(row().querySelector('button[aria-label="Unpin conversation"]')).not.toBeNull()
			);
			await userEvent.click(row().querySelector('button[aria-label="Unpin conversation"]')!);
			await vi.waitFor(() =>
				expect(readCache().at(-1)).toMatchObject({ conversation_id: 'chat_old', is_pinned: false })
			);
			expect(
				fetchMock.mock.calls.some(([input]) => requestPath(input).includes('chat_old/messages'))
			).toBe(false);
		}
	);

	it.each([false, true])(
		'loads only the next ten history entries when scrolling (embedded=%s)',
		async (embedded) => {
			const items = [
				session,
				...Array.from({ length: 24 }, (_, index) => ({
					...session,
					conversation_id: `chat_older_${index}`,
					title: `Comparison ${index}`,
					updated_at: new Date(Date.parse(createdAt) - (index + 1) * 1000).toISOString()
				}))
			];
			const offsets: number[] = [];
			let failNextPage = true;
			installApi();
			const original = fetchMock.getMockImplementation()!;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				if (
					requestPath(input) === '/api/v1/conversations' &&
					requestMethod(input, init) === 'GET'
				) {
					const url = new URL(String(input), 'http://localhost');
					const limit = Number(url.searchParams.get('limit'));
					const offset = Number(url.searchParams.get('offset') ?? 0);
					expect(limit).toBe(10);
					offsets.push(offset);
					if (offset === 10 && failNextPage) {
						failNextPage = false;
						return Promise.resolve(jsonResponse({}, 200205, 'History temporarily unavailable'));
					}
					return Promise.resolve(
						jsonResponse({ items: items.slice(offset, offset + limit), limit, offset })
					);
				}
				return original(input, init);
			});
			render(Conversation, { embedded });
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			if (embedded)
				await browserPage
					.getByRole('button', { name: 'Conversation history', exact: true })
					.click();
			else if (window.innerWidth <= 820)
				await browserPage.getByRole('button', { name: 'Show history', exact: true }).click();
			const container = document.querySelector(
				embedded ? '.embedded-history' : '.history-list'
			) as HTMLElement;
			const rowCount = () =>
				container.querySelectorAll(embedded ? '.embedded-history-item' : '.history-item').length;
			await vi.waitFor(() => expect(rowCount()).toBe(10));
			container.scrollTop = container.scrollHeight;
			container.dispatchEvent(new Event('scroll'));
			await expect
				.element(browserPage.getByText('History temporarily unavailable', { exact: true }))
				.toBeVisible();
			expect(rowCount()).toBe(10);
			await browserPage
				.getByRole('button', { name: 'Load more conversations', exact: true })
				.click();
			await vi.waitFor(() => expect(rowCount()).toBe(20));
			container.scrollTop = container.scrollHeight;
			container.dispatchEvent(new Event('scroll'));
			await vi.waitFor(() => expect(rowCount()).toBe(25));
			expect(
				new Set(
					JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!).map(
						(item: { conversation_id: string }) => item.conversation_id
					)
				).size
			).toBe(25);
			expect(offsets).toContain(10);
			expect(offsets).toContain(20);
			expect(container.querySelector('button[aria-label="Load more conversations"]')).toBeNull();
		}
	);

	it('keeps history unchanged and permits retry after a pin request fails', async () => {
		installApi();
		const original = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) =>
			requestPath(input).endsWith('/pin')
				? Promise.resolve(jsonResponse({}, 200000, 'Pin could not be saved'))
				: original(input, init)
		);
		await renderReady();
		if (window.innerWidth <= 820)
			await browserPage.getByRole('button', { name: 'Show history', exact: true }).click();
		await browserPage.getByRole('button', { name: 'Pin conversation', exact: true }).click();
		await expect
			.element(
				browserPage.getByText('The request could not be completed. Please try again.', {
					exact: true
				})
			)
			.toBeVisible();
		await expect
			.element(browserPage.getByRole('button', { name: 'Pin conversation', exact: true }))
			.toBeEnabled();
		expect(
			JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!)[0].is_pinned
		).toBe(false);
	});

	it('rechecks page boundaries after unpinning when the first refresh fails', async () => {
		const old = {
			...session,
			conversation_id: 'chat_old',
			title: 'Pinned old comparison',
			is_pinned: true,
			updated_at: '2026-08-18T08:00:00+00:00'
		};
		const others = Array.from({ length: 20 }, (_, index) => ({
			...session,
			conversation_id: `comparison_${index}`,
			title: `Comparison ${index}`,
			updated_at: new Date(Date.parse(createdAt) - (index + 1) * 1000).toISOString()
		}));
		let failRefresh = false;
		installApi();
		const original = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			const path = requestPath(input);
			if (path === '/api/v1/conversations/chat_old/pin') {
				old.is_pinned = false;
				failRefresh = true;
				return Promise.resolve(jsonResponse(old));
			}
			if (path === '/api/v1/conversations' && requestMethod(input, init) === 'GET') {
				if (failRefresh) {
					failRefresh = false;
					return Promise.resolve(jsonResponse({}, 200205, 'Request failed.'));
				}
				const offset = Number(
					new URL(String(input), 'http://localhost').searchParams.get('offset') ?? 0
				);
				const ordered = old.is_pinned ? [old, session, ...others] : [session, ...others, old];
				return Promise.resolve(
					jsonResponse({ items: ordered.slice(offset, offset + 10), limit: 10, offset })
				);
			}
			return original(input, init);
		});
		await renderReady();
		if (window.innerWidth <= 820)
			await browserPage.getByRole('button', { name: 'Show history', exact: true }).click();
		await browserPage.getByRole('button', { name: 'Unpin conversation', exact: true }).click();
		await expect
			.element(browserPage.getByRole('button', { name: 'Load more conversations', exact: true }))
			.toBeEnabled();
		(
			document.querySelector('button[aria-label="Load more conversations"]') as HTMLButtonElement
		).click();
		const readIds = () =>
			JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!).map(
				(item: { conversation_id: string }) => item.conversation_id
			);
		await vi.waitFor(() =>
			expect(readIds()).toEqual([session, ...others].slice(0, 20).map((item) => item.conversation_id))
		);
	});

	it.each(['pin', 'page'])('ignores a late history %s response after logout', async (operation) => {
		const items = [
			session,
			...Array.from({ length: 9 }, (_, index) => ({
				...session,
				conversation_id: `chat_${index + 2}`,
				title: `Comparison ${index}`
			}))
		];
		installApi();
		const original = fetchMock.getMockImplementation()!;
		let finish!: (response: Response) => void;
		let pendingSignal: AbortSignal | null | undefined;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			const path = requestPath(input);
			if (path.endsWith('/user-api/v1/logout')) return Promise.resolve(jsonResponse({}));
			if (path.endsWith('/pin') || String(input).includes('offset=10')) {
				pendingSignal = init?.signal;
				return new Promise<Response>((resolve) => {
					finish = resolve;
				});
			}
			if (path === '/api/v1/conversations' && requestMethod(input, init) === 'GET') {
				return Promise.resolve(jsonResponse({ items, limit: 10, offset: 0 }));
			}
			return original(input, init);
		});
		await renderReady();
		if (window.innerWidth <= 820)
			await browserPage.getByRole('button', { name: 'Show history', exact: true }).click();
		if (operation === 'pin') {
			const firstPin = document.querySelector(
				'.history-item button[aria-label="Pin conversation"]'
			)!;
			await userEvent.click(firstPin);
		} else {
			(
				document.querySelector('button[aria-label="Load more conversations"]') as HTMLButtonElement
			).click();
		}
		await vi.waitFor(() => expect(finish).toBeDefined());
		await logout();
		expect(pendingSignal?.aborted).toBe(true);
		finish(
			jsonResponse(
				operation === 'pin'
					? { ...session, is_pinned: true }
					: {
							items: [{ ...session, conversation_id: 'private_late', title: 'Private late comparison' }],
							limit: 10,
							offset: 10
						}
			)
		);
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeDisabled();
		expect(document.querySelectorAll('.history-item')).toHaveLength(0);
		expect(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')).toBeNull();
	});

	it.each([false, true])(
		'keeps a newly created session when parallel history arrives first (embedded=%s)',
		async (embedded) => {
			installApi();
			const original = fetchMock.getMockImplementation()!;
			let finishCreation: ((response: Response) => void) | undefined;
			let historyRequested = false;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				if (requestPath(input) === '/api/v1/conversations') {
					if (requestMethod(input, init) === 'GET') {
						historyRequested = true;
						return Promise.resolve(jsonResponse({ items: [], limit: 12, offset: 0 }));
					}
					if (requestMethod(input, init) === 'POST') {
						return new Promise<Response>((resolve) => {
							finishCreation = resolve;
						});
					}
				}
				return original(input, init);
			});
			render(Conversation, { embedded });
			await vi.waitFor(() => expect(finishCreation).toBeTypeOf('function'));
			expect(historyRequested).toBe(true);
			finishCreation!(jsonResponse(session, 200, 'Request failed.'));
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			expect(
				JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!)
			).toEqual([expect.objectContaining({ conversation_id: session.conversation_id })]);
		}
	);

	it('removes server-deleted conversations from cached history', async () => {
		const deleted = { ...session, conversation_id: 'chat_deleted', title: 'Deleted comparison' };
		localStorage.setItem('lens.chatSessionHistory.researcher_1:col_123', JSON.stringify([deleted]));
		installApi();
		const original = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			if (requestPath(input) === '/api/v1/conversations' && requestMethod(input, init) === 'GET') {
				return Promise.resolve(jsonResponse({ items: [session], limit: 12, offset: 0 }));
			}
			return original(input, init);
		});
		await renderReady();
		expect(
			JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!)
		).toEqual([expect.objectContaining({ conversation_id: session.conversation_id })]);
		expect(
			fetchMock.mock.calls.some(([input]) => requestPath(input).includes('chat_deleted'))
		).toBe(false);
	});

	it.each(['focus', 'embedded history'])(
		'refreshes remote conversation additions, deletions, and status on %s',
		async (trigger) => {
			const remote = {
				...session,
				conversation_id: 'chat_remote',
				title: 'Compare tensile conditions',
				status: 'idle'
			};
			let items: Array<Record<string, unknown>> = [session];
			installApi();
			const original = fetchMock.getMockImplementation()!;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				const path = requestPath(input);
				if (path === '/api/v1/conversations' && requestMethod(input, init) === 'GET') {
					return Promise.resolve(jsonResponse({ items, limit: 12, offset: 0 }));
				}
				if (path === '/api/v1/conversations/chat_remote/messages') {
					return Promise.resolve(
						jsonResponse({ items: [], feedback: [], pending_approval: null, running: true })
					);
				}
				return original(input, init);
			});
			render(Conversation, { embedded: trigger === 'embedded history' });
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			const refresh = async () => {
				if (trigger === 'focus') window.dispatchEvent(new Event('focus'));
				else await browserPage.getByRole('button', { name: 'Conversation history' }).click();
			};
			items = [session, remote];
			await refresh();
			await vi.waitFor(() =>
				expect(
					JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!)
				).toHaveLength(2)
			);
			expect(fetchMock.mock.calls.some(([input]) => requestPath(input).endsWith('/messages'))).toBe(
				false
			);
			if (trigger === 'embedded history') await refresh();
			items = [session, { ...remote, status: 'running' }];
			await refresh();
			await vi.waitFor(() =>
				expect(
					JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!).find(
						(item: { conversation_id: string }) => item.conversation_id === remote.conversation_id
					).status
				).toBe('running')
			);
			if (trigger === 'embedded history') await refresh();
			items = [session];
			await refresh();
			await vi.waitFor(() =>
				expect(
					JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!)
				).toHaveLength(1)
			);
			expect(
				localStorage.getItem(
					`lens.chatSession.researcher_1:col_123${trigger === 'embedded history' ? ':documents' : ''}`
				)
			).toBe(session.conversation_id);
			expect(
				fetchMock.mock.calls.filter(([input, init]) => requestMethod(input, init) === 'POST')
			).toHaveLength(1);
		}
	);

	it('keeps cached history when the server index is unavailable', async () => {
		const cached = { ...session, conversation_id: 'chat_cached', title: 'Compare specimen orientation' };
		localStorage.setItem('lens.chatSessionHistory.researcher_1:col_123', JSON.stringify([cached]));
		installApi();
		const original = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			if (requestPath(input) === '/api/v1/conversations' && requestMethod(input, init) === 'GET') {
				return Promise.resolve(jsonResponse({}, 200205, 'Temporarily unavailable'));
			}
			return original(input, init);
		});
		await renderReady();
		expect(
			JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!)
		).toEqual(
			expect.arrayContaining([
				expect.objectContaining({ conversation_id: session.conversation_id }),
				expect.objectContaining({ conversation_id: cached.conversation_id, title: cached.title })
			])
		);
	});

	it('explains why a conversation with saved versions cannot be deleted', async () => {
		installApi();
		const original = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			if (requestMethod(input, init) === 'DELETE') {
				return Promise.resolve(
					jsonResponse({ code: 'chat_session_has_branches' }, 200204, 'Request failed.')
				);
			}
			return original(input, init);
		});
		const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
		try {
			await renderReady();
			if (window.innerWidth <= 820)
				await browserPage.getByRole('button', { name: 'Show history' }).click();
			await browserPage.getByRole('button', { name: 'Delete conversation' }).click();
			await expect
				.element(browserPage.getByRole('alert'))
				.toHaveTextContent('Delete those versions first.');
			expect(localStorage.getItem('lens.chatSession.researcher_1:col_123')).toBe(
				session.conversation_id
			);
			expect(
				JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!)
			).toHaveLength(1);
		} finally {
			confirm.mockRestore();
		}
	});

	it.each(['manual', 'automatic', 'read failure'])(
		'keeps an in-flight approval recoverable until its result arrives: %s',
		async (mode) => {
			const call = pendingCall();
			const request = message('request', 'assistant', '', {
				tool_calls: [
					{
						tool_call_id: call.tool_call_id,
						name: call.name,
						arguments: call.arguments,
						position: 0
					}
				]
			});
			localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
			installApi({ trajectory: { feedback: [], items: [request], pending_approval: call } });
			const original = fetchMock.getMockImplementation()!;
			let running = false;
			let completed = false;
			let readFails = false;
			let decisions = 0;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				if (requestPath(input).endsWith('/decision')) {
					running = true;
					decisions += 1;
					return Promise.reject(new TypeError('Connection lost'));
				}
				if (
					running &&
					requestPath(input).endsWith('/messages') &&
					requestMethod(input, init) === 'GET'
				) {
					if (readFails) return Promise.reject(new TypeError('Recovery connection lost'));
					return Promise.resolve(
						jsonResponse({
							feedback: [],
							pending_approval: null,
							items: completed
								? [
										request,
										message('result', 'tool', '', {
											tool_call_id: call.tool_call_id,
											tool_result: baseToolResult(call.tool_call_id)
										}),
										message('answer', 'assistant', 'The approved research question was created.')
									]
								: [request]
						})
					);
				}
				return original(input, init);
			});
			render(Page);
			await browserPage.getByRole('button', { name: 'Approve and create', exact: true }).click();
			await browserPage.getByRole('button', { name: 'Retry conversation', exact: true }).click();
			await expect.element(browserPage.getByTestId('research-recovery')).toBeVisible();
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeDisabled();
			if (mode === 'read failure') {
				readFails = true;
				await browserPage.getByRole('button', { name: 'Check result', exact: true }).click();
				await expect
					.element(
						browserPage.getByText(
							'Connection lost. The background task may still be running. Check the saved result before sending again.',
							{ exact: true }
						)
					)
					.toBeVisible();
				await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeDisabled();
				readFails = false;
			}
			completed = true;
			if (mode !== 'automatic')
				await browserPage.getByRole('button', { name: 'Check result', exact: true }).click();
			await expect
				.element(
					browserPage.getByText('The approved research question was created.', { exact: true })
				)
				.toBeVisible();
			await expect.element(browserPage.getByTestId('research-recovery')).not.toBeInTheDocument();
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			expect(decisions).toBe(1);
		}
	);

	it('aborts recovery and ignores its saved result after logout', async () => {
		const call = pendingCall();
		const request = message('request', 'assistant', '', {
			tool_calls: [
				{ tool_call_id: call.tool_call_id, name: call.name, arguments: call.arguments, position: 0 }
			]
		});
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		installApi({ trajectory: { feedback: [], items: [request], pending_approval: null } });
		render(Page);
		await expect.element(browserPage.getByTestId('research-recovery')).toBeVisible();
		const original = fetchMock.getMockImplementation()!;
		let finish!: (response: Response) => void;
		let signal: AbortSignal | null | undefined;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			if (requestPath(input).endsWith('/messages')) {
				signal = init?.signal;
				return new Promise<Response>((resolve) => {
					finish = resolve;
				});
			}
			return original(input, init);
		});
		await browserPage.getByRole('button', { name: 'Check result', exact: true }).click();
		await logout().catch(() => undefined);
		await expect.element(browserPage.getByTestId('research-recovery')).not.toBeInTheDocument();
		expect(signal?.aborted).toBe(true);
		finish(
			jsonResponse({
				feedback: [],
				pending_approval: null,
				items: [message('private_answer', 'assistant', 'Private recovered research result')]
			})
		);
		await expect
			.element(browserPage.getByText('Private recovered research result', { exact: true }))
			.not.toBeInTheDocument();
		expect(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')).toBeNull();
	});

	it.each([false, true])(
		'recovers a saved approval after a lost response, trajectory unavailable initially: %s',
		async (unavailable) => {
			const call = pendingCall();
			const request = message('approval_request', 'assistant', '', {
				tool_calls: [
					{
						tool_call_id: call.tool_call_id,
						name: call.name,
						arguments: call.arguments,
						position: 0
					}
				]
			});
			localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
			installApi({ trajectory: { feedback: [], items: [request], pending_approval: call } });
			const original = fetchMock.getMockImplementation()!;
			let decisions = 0;
			let saved = false;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				const path = requestPath(input);
				if (path.endsWith('/decision')) {
					decisions += 1;
					saved = true;
					if (decisions === 1) return Promise.reject(new TypeError('Failed to fetch'));
					return Promise.resolve(
						jsonResponse({
							status: 'completed',
							messages: [],
							pending_approval: null,
							completion_reason: null,
							warnings: [],
							error_code: null
						})
					);
				}
				if (saved && path.endsWith('/messages') && requestMethod(input, init) === 'GET') {
					if (unavailable && decisions === 1) return Promise.reject(new TypeError('Offline'));
					return Promise.resolve(
						jsonResponse({
							feedback: [],
							items: [
								request,
								message('saved_tool_result', 'tool', '', {
									tool_call_id: call.tool_call_id,
									tool_result: baseToolResult(call.tool_call_id)
								}),
								message('saved_write', 'assistant', 'The approved research question was created.')
							],
							pending_approval: null
						})
					);
				}
				return original(input, init);
			});
			render(Page);
			const approve = browserPage.getByRole('button', { name: 'Approve and create', exact: true });
			await approve.click();
			if (unavailable) {
				await expect.element(browserPage.getByRole('alert')).toBeInTheDocument();
				await approve.click();
			}
			await expect
				.element(
					browserPage.getByText('The approved research question was created.', { exact: true })
				)
				.toBeInTheDocument();
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			await expect.element(browserPage.getByRole('alert')).not.toBeInTheDocument();
			expect(decisions).toBe(unavailable ? 2 : 1);
		}
	);

	it('keeps an uncertain approval visible as an error until its saved result can be loaded', async () => {
		const call = pendingCall();
		const request = message('request', 'assistant', '', {
			tool_calls: [
				{
					tool_call_id: call.tool_call_id,
					name: call.name,
					arguments: call.arguments,
					position: 0
				}
			]
		});
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		installApi({ trajectory: { feedback: [], items: [request], pending_approval: call } });
		const original = fetchMock.getMockImplementation()!;
		let running = false;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			if (requestPath(input).endsWith('/decision')) {
				running = true;
				return Promise.reject(new TypeError('Connection lost'));
			}
			if (running && requestPath(input).endsWith('/messages'))
				return Promise.resolve(
					jsonResponse({ feedback: [], items: [request], pending_approval: null })
				);
			return original(input, init);
		});
		render(Page);
		await browserPage.getByRole('button', { name: 'Approve and create', exact: true }).click();
		await expect.element(browserPage.getByRole('alert')).toHaveTextContent('Connection lost');
		await expect
			.element(browserPage.getByRole('button', { name: 'Retry conversation', exact: true }))
			.toBeEnabled();
	});

	it.each([true, false])(
		'recovers a lost upload through the server, recovery available: %s',
		async (available) => {
			const file = new File(['%PDF-1.7'], 'LPBF-study.pdf', { type: 'application/pdf' });
			let stored = false;
			const preparation = vi.fn((id: string) =>
				jsonResponse(queuedPreparation(id), 200, 'Request failed.')
			);
			installApi({
				uploadDocument: () => {
					if (!stored) {
						stored = true;
						return Promise.reject(new TypeError('Failed to fetch'));
					}
					return available
						? jsonResponse(uploadedDocument(file, 'doc_saved'))
						: jsonResponse({}, 200205, 'Upload recovery unavailable');
				},
				prepareDocument: preparation
			});
			await renderReady();
			await browserPage.getByLabelText('Choose PDF papers').upload(file);
			await browserPage
				.getByRole('button', { name: 'Upload and prepare 1 paper', exact: true })
				.click();
			await browserPage.getByRole('button', { name: 'Retry failed paper', exact: true }).click();
			expect(
				fetchMock.mock.calls.some(([input]) =>
					String(input).endsWith('/documents?reuse_existing=true')
				)
			).toBe(true);
			if (available) {
				await expect
					.element(browserPage.getByText('Preparation queued', { exact: true }))
					.toBeInTheDocument();
				expect(preparation.mock.calls).toEqual([['doc_saved']]);
			} else {
				await expect
					.element(browserPage.getByRole('button', { name: 'Retry failed paper', exact: true }))
					.toBeEnabled();
				expect(preparation).not.toHaveBeenCalled();
				await expect
					.element(browserPage.getByText('Already in this workspace', { exact: true }))
					.not.toBeInTheDocument();
			}
		}
	);

	it.each([true, false])(
		'reconciles a sent Source after navigation, persisted: %s',
		async (persisted) => {
			const source = {
				resource_ref: { resource_type: 'source', resource_id: 'doc_1:results', href: null },
				workspace_id: 'col_123',
				document_id: 'doc_1',
				document_title: 'LPBF study',
				source_kind: 'text_window',
				source_ref: 'results',
				page: 3,
				quote: 'The grain size decreased after heat treatment.',
				heading_path: 'Results',
				quote_truncated: false
			};
			sessionStorage.setItem(
				'lens.chatSourceContext.researcher_1:col_123',
				JSON.stringify({ contexts: [source] })
			);
			const question = 'Explain this grain-size result';
			installApi({
				trajectory: {
					feedback: [],
					items: persisted
						? [
								message('saved_user', 'user', question, { source_contexts: [source] }),
								message('saved_answer', 'assistant', 'Persisted answer after navigation')
							]
						: [],
					pending_approval: null
				}
			});
			const original = fetchMock.getMockImplementation()!;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				const path = requestPath(input);
				if (
					path === '/api/v1/conversations' &&
					requestBody(input, init)?.workspace_id === 'col_456'
				)
					return Promise.resolve(
						jsonResponse(
							{ ...session, conversation_id: 'chat_2', workspace_id: 'col_456' },
							200,
							'Request failed.'
						)
					);
				if (path.endsWith('/messages') && requestMethod(input, init) === 'POST')
					return Promise.resolve(
						new Response(
							new ReadableStream({
								start(controller) {
									controller.enqueue(
										new TextEncoder().encode(
											'event: text_delta\ndata: {"content":"Reading source"}\n\n'
										)
									);
								}
							}),
							{ headers: { 'Content-Type': 'text/event-stream' } }
						)
					);
				return original(input, init);
			});
			const composer = await renderReady();
			await send(question, composer);
			await expect
				.element(browserPage.getByText('Reading source', { exact: true }))
				.toBeInTheDocument();
			setPage({
				params: { id: 'col_456' },
				url: new URL('http://localhost/workspaces/col_456/assistant')
			});
			await expect.element(composer).toBeEnabled();
			setPage({
				params: { id: 'col_123' },
				url: new URL('http://localhost/workspaces/col_123/assistant')
			});
			await expect.element(composer).toBeEnabled();
			const pendingSource = browserPage.getByTestId('pending-source-context');
			if (persisted) {
				await expect
					.element(browserPage.getByText('Persisted answer after navigation'))
					.toBeInTheDocument();
				await expect.element(pendingSource).not.toBeInTheDocument();
			} else {
				await expect.element(pendingSource).toBeInTheDocument();
			}
		}
	);

	it('keeps a saved rating when approval recovery returns an older feedback snapshot', async () => {
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		const answer = message('answer', 'assistant', 'Review the test temperatures before comparing.');
		const call = pendingCall();
		const request = message('request', 'assistant', '', {
			tool_calls: [
				{ tool_call_id: call.tool_call_id, name: call.name, arguments: call.arguments, position: 0 }
			]
		});
		installApi({ trajectory: { items: [answer, request], pending_approval: call, feedback: [] } });
		const original = fetchMock.getMockImplementation()!;
		let finishFeedback!: (response: Response) => void;
		let finishRecovery!: (response: Response) => void;
		const saving = new Promise<Response>((resolve) => {
			finishFeedback = resolve;
		});
		const recovering = new Promise<Response>((resolve) => {
			finishRecovery = resolve;
		});
		let approvalSent = false;
		let recoveryStarted = false;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			const path = requestPath(input);
			if (path.endsWith('/feedback')) return saving;
			if (path.endsWith('/decision')) {
				approvalSent = true;
				return Promise.reject(new TypeError('Lost approval response'));
			}
			if (approvalSent && path.endsWith('/messages')) {
				recoveryStarted = true;
				return recovering;
			}
			return original(input, init);
		});
		render(Page);
		const helpful = browserPage.getByRole('button', { name: 'Helpful', exact: true });
		await helpful.click();
		await browserPage.getByRole('button', { name: 'Approve and create', exact: true }).click();
		await vi.waitFor(() => expect(recoveryStarted).toBe(true));
		finishFeedback(
			jsonResponse({
				feedback_id: 'feedback-1',
				message_id: answer.message_id,
				conversation_id: session.conversation_id,
				user_id: session.user_id,
				rating: 'helpful',
				reason: null,
				comment: null,
				response_digest: 'a'.repeat(64),
				created_at: createdAt,
				updated_at: createdAt
			})
		);
		await expect.element(helpful).toHaveAttribute('aria-pressed', 'true');
		finishRecovery(jsonResponse({ items: [answer], pending_approval: null, feedback: [] }));
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
		await expect.element(helpful).toHaveAttribute('aria-pressed', 'true');
	});

	it.each(['workspace', 'account'])(
		'aborts pending feedback and ignores its response after changing %s',
		async (scope) => {
			localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
			installApi({
				trajectory: {
					items: [message('answer', 'assistant', 'Compare matching tensile test conditions.')],
					pending_approval: null,
					feedback: []
				}
			});
			const original = fetchMock.getMockImplementation()!;
			let finish!: (response: Response) => void;
			const pending = new Promise<Response>((resolve) => {
				finish = resolve;
			});
			let signal: AbortSignal | undefined;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				if (requestPath(input).endsWith('/feedback')) {
					signal = init?.signal ?? undefined;
					return pending;
				}
				if (requestPath(input) === '/api/v1/conversations')
					return Promise.resolve(
						jsonResponse({
							...session,
							conversation_id: 'chat_new',
							workspace_id: scope === 'workspace' ? 'col_456' : 'col_123',
							user_id: scope === 'account' ? 'researcher_2' : session.user_id
						})
					);
				return original(input, init);
			});
			render(Page);
			await browserPage.getByRole('button', { name: 'Helpful', exact: true }).click();
			await expect.element(browserPage.getByText('Saving...', { exact: true })).toBeVisible();
			if (scope === 'workspace')
				setPage({
					params: { id: 'col_456' },
					url: new URL('http://localhost/workspaces/col_456/assistant')
				});
			else
				authState.set({
					status: 'authenticated',
					user: { user_id: 'researcher_2', email: 'other@example.test' }
				});
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			expect(signal?.aborted).toBe(true);
			finish(jsonResponse({}, 200205, 'Previous feedback failed'));
			await new Promise(requestAnimationFrame);
			await expect
				.element(browserPage.getByText('Could not save feedback. Please try again.'))
				.not.toBeInTheDocument();
			await expect
				.element(browserPage.getByRole('button', { name: 'Helpful', exact: true }))
				.not.toBeInTheDocument();
		}
	);

	it.each([503, 403, 'offline'] as const)(
		'retains the selected conversation after %s and retries it',
		async (failure) => {
			localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
			const history = [
				{
					conversation_id: session.conversation_id,
					title: 'Compare LPBF grain morphology',
					updated_at: createdAt
				}
			];
			localStorage.setItem('lens.chatSessionHistory.researcher_1:col_123', JSON.stringify(history));
			installApi({
				trajectory: {
					feedback: [],
					items: [message('restored', 'assistant', 'Original conversation recovered')],
					pending_approval: null
				}
			});
			const original = fetchMock.getMockImplementation()!;
			let unavailable = true;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				if (requestPath(input) === '/api/v1/conversations/chat_1' && unavailable)
					return failure === 'offline'
						? Promise.reject(new TypeError('Failed to fetch'))
						: Promise.resolve(
								jsonResponse(
									{},
									({ 403: 200203, 503: 200205 } as const)[failure],
									'Temporarily unavailable'
								)
							);
				return original(input, init);
			});
			render(Page);
			await expect.element(browserPage.getByRole('alert')).toBeInTheDocument();
			expect(localStorage.getItem('lens.chatSession.researcher_1:col_123')).toBe(
				session.conversation_id
			);
			expect(
				JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')!)
			).toEqual(history);
			expect(
				fetchMock.mock.calls.some(([input, init]) => requestMethod(input, init) === 'POST')
			).toBe(false);
			unavailable = false;
			await browserPage.getByRole('button', { name: 'Retry conversation' }).click();
			await expect
				.element(browserPage.getByText('Original conversation recovered'))
				.toBeInTheDocument();
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
		}
	);

	it('removes a missing session only after an explicit not-found response', async () => {
		localStorage.setItem('lens.chatSession.researcher_1:col_123', 'missing');
		localStorage.setItem(
			'lens.chatSessionHistory.researcher_1:col_123',
			JSON.stringify([
				{ conversation_id: 'missing', title: 'Missing conversation', updated_at: createdAt }
			])
		);
		installApi();
		const original = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) =>
			requestPath(input).endsWith('/missing')
				? Promise.resolve(jsonResponse({}, 200201, 'Not found'))
				: original(input, init)
		);
		await renderReady();
		expect(localStorage.getItem('lens.chatSession.researcher_1:col_123')).toBe(session.conversation_id);
		await expect.element(browserPage.getByText('Missing conversation')).not.toBeInTheDocument();
	});

	it('clears private conversation data on logout and isolates the next account', async () => {
		const privateTitle = 'Unpublished alloy treatment result';
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		localStorage.setItem(
			'lens.chatSessionHistory.researcher_1:col_123',
			JSON.stringify([
				{ conversation_id: session.conversation_id, title: privateTitle, updated_at: createdAt }
			])
		);
		installApi({
			trajectory: {
				feedback: [],
				items: [message('private', 'user', privateTitle)],
				pending_approval: null
			}
		});
		const original = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			const path = requestPath(input);
			if (path.endsWith('/user-api/v1/logout')) return Promise.resolve(jsonResponse({}));
			if (path.endsWith('/user-api/v1/login'))
				return Promise.resolve(
					new Response(JSON.stringify({ user_id: 'researcher_2', email: 'second@example.test' }), {
						headers: { 'Content-Type': 'application/json' }
					})
				);
			if (path === '/api/v1/conversations')
				return Promise.resolve(
					jsonResponse(
						{ ...session, user_id: 'researcher_2', conversation_id: 'chat_2' },
						200,
						'Request failed.'
					)
				);
			return original(input, init);
		});
		await renderReady();
		await expect.element(browserPage.getByTestId('user-message')).toHaveTextContent(privateTitle);
		await logout();
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeDisabled();
		expect(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_123')).toBeNull();
		await expect.element(browserPage.getByTestId('user-message')).not.toBeInTheDocument();
		await login('second@example.test', 'test-only');
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
		await expect.element(browserPage.getByText(privateTitle)).not.toBeInTheDocument();
		expect(localStorage.getItem('lens.chatSession.researcher_2:col_123')).toBe('chat_2');
	});

	it.each([true, false])(
		'consumes Source handoff only when recovery confirms persistence: %s',
		async (persisted) => {
			const source = {
				resource_ref: { resource_type: 'source', resource_id: 'doc_1:results', href: null },
				workspace_id: 'col_123',
				document_id: 'doc_1',
				document_title: 'LPBF alloy study',
				source_kind: 'text_window',
				source_ref: 'results',
				page: 3,
				quote: 'The grain size decreased after heat treatment.',
				heading_path: 'Results',
				quote_truncated: false
			};
			sessionStorage.setItem(
				'lens.chatSourceContext.researcher_1:col_123',
				JSON.stringify({ contexts: [source] })
			);
			const question = 'Explain this grain-size result';
			installApi({
				trajectory: {
					feedback: [],
					items: persisted
						? [
								message('saved_user', 'user', question, { source_contexts: [source] }),
								message('saved_answer', 'assistant', 'Recovered persisted answer')
							]
						: [],
					pending_approval: null
				},
				messageTurn: {
					status: 'completed',
					completion_reason: 'model_answer',
					warnings: [],
					messages: [
						message('next_user', 'user', 'List all papers'),
						message('next_answer', 'assistant', 'Paper list')
					],
					pending_approval: null,
					error_code: null
				}
			});
			const original = fetchMock.getMockImplementation()!;
			let submissions = 0;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				if (
					requestPath(input).endsWith('/messages') &&
					requestMethod(input, init) === 'POST' &&
					++submissions === 1
				) {
					return Promise.resolve(
						new Response('event: text_delta\ndata: {"content":"Partial answer"}\n\n', {
							headers: { 'Content-Type': 'text/event-stream' }
						})
					);
				}
				return original(input, init);
			});
			const composer = await renderReady();
			await send(question, composer);
			await expect.element(browserPage.getByRole('alert')).toBeInTheDocument();
			await expect.element(composer).toBeEnabled();
			if (persisted) {
				await expect
					.element(browserPage.getByText('Recovered persisted answer'))
					.toBeInTheDocument();
				expect(sessionStorage.getItem('lens.chatSourceContext.researcher_1:col_123')).toBeNull();
				await send('List all papers', composer);
				await expect
					.element(browserPage.getByText('Paper list', { exact: true }))
					.toBeInTheDocument();
				const posts = fetchMock.mock.calls.filter(
					([input, init]) =>
						requestPath(input).endsWith('/messages') && requestMethod(input, init) === 'POST'
				);
				expect(requestBody(posts[1][0], posts[1][1])).not.toHaveProperty('source_contexts');
			} else {
				await expect.element(composer).toHaveValue(question);
				await expect.element(browserPage.getByTestId('pending-source-attachments')).toBeVisible();
				expect(
					JSON.parse(sessionStorage.getItem('lens.chatSourceContext.researcher_1:col_123')!)
				).toMatchObject({ contexts: [source] });
				expect(
					JSON.parse(sessionStorage.getItem('lens.chatSourceContext.researcher_1:col_123')!)
				).not.toHaveProperty('submission');
			}
		}
	);

	it('opens with a welcoming research prompt and a top-left workspace return link', async () => {
		installApi();
		await renderReady();

		await expect
			.element(browserPage.getByText('Hello. What would you like to investigate?'))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('link', { name: 'Back to workspace' }))
			.toHaveAttribute('href', '/workspaces/col_123');
	});

	it.each(['creation', 'trajectory', 'failure'])(
		'ignores a stale session %s after switching workspaces',
		async (stage) => {
			let finish!: (response: Response) => void;
			const pending = new Promise<Response>((resolve) => {
				finish = resolve;
			});
			if (stage !== 'creation')
				localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				const path = requestPath(input);
				if (path === '/api/v1/conversations') {
					return requestBody(input, init).workspace_id === 'col_456'
						? Promise.resolve(
								jsonResponse({ ...session, conversation_id: 'chat_2', workspace_id: 'col_456' })
							)
						: pending;
				}
				if (path.endsWith('/messages') || stage === 'failure') return pending;
				return Promise.resolve(jsonResponse(session));
			});
			render(Page);
			await vi.waitFor(() =>
				expect(fetchMock).toHaveBeenCalledTimes(stage === 'trajectory' ? 3 : 2)
			);
			setPage({
				params: { id: 'col_456' },
				url: new URL('http://localhost/workspaces/col_456/assistant')
			});
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			finish(
				stage === 'creation'
					? jsonResponse(session)
					: stage === 'failure'
						? jsonResponse({}, 200205, 'Old workspace unavailable')
						: jsonResponse({
								feedback: [],
								items: [message('old', 'assistant', 'Old workspace answer')],
								pending_approval: pendingCall()
							})
			);
			await new Promise(requestAnimationFrame);
			await new Promise(requestAnimationFrame);
			expect(localStorage.getItem('lens.chatSession.researcher_1:col_456')).toBe('chat_2');
			expect(
				JSON.parse(localStorage.getItem('lens.chatSessionHistory.researcher_1:col_456')!)[0]
					.conversation_id
			).toBe('chat_2');
			await expect.element(browserPage.getByText('Old workspace answer')).not.toBeInTheDocument();
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
		}
	);

	it.each(['message', 'approval'])(
		'ignores a late %s result in a different workspace',
		async (operation) => {
			let finish!: (response: Response) => void;
			const pending = new Promise<Response>((resolve) => {
				finish = resolve;
			});
			localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
			installApi({
				trajectory: {
					feedback: [],
					items: [],
					pending_approval: operation === 'approval' ? pendingCall() : null
				}
			});
			const original = fetchMock.getMockImplementation()!;
			fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
				if (requestPath(input) === '/api/v1/conversations')
					return Promise.resolve(
						jsonResponse({ ...session, conversation_id: 'chat_2', workspace_id: 'col_456' })
					);
				if (requestMethod(input, init) === 'POST') return pending;
				return original(input, init);
			});
			render(Page);
			if (operation === 'message') {
				await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
				await send(
					'Compare grain morphology',
					browserPage.getByLabelText('Message', { exact: true })
				);
			} else {
				await browserPage.getByRole('button', { name: 'Approve and create', exact: true }).click();
			}
			const request = fetchMock.mock.calls.find(
				([input, init]) => requestMethod(input, init) === 'POST'
			);
			setPage({
				params: { id: 'col_456' },
				url: new URL('http://localhost/workspaces/col_456/assistant')
			});
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			expect(request?.[1]?.signal.aborted).toBe(true);
			const turn: AgentTurn = {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [message('old', 'assistant', 'Old workspace answer')],
				pending_approval: null,
				error_code: null
			};
			finish(operation === 'message' ? streamResponse(turn) : jsonResponse(turn));
			await new Promise(requestAnimationFrame);
			await new Promise(requestAnimationFrame);
			await expect.element(browserPage.getByText('Old workspace answer')).not.toBeInTheDocument();
			await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
			expect(localStorage.getItem('lens.chatSession.researcher_1:col_456')).toBe('chat_2');
		}
	);

	it('finishes an active paper in its original workspace without starting remaining uploads after navigation', async () => {
		let finish!: (response: Response) => void;
		const pending = new Promise<Response>((resolve) => {
			finish = resolve;
		});
		installApi({
			uploadDocument: () => pending,
			prepareDocument: (id) => jsonResponse(queuedPreparation(id), 200, 'Request failed.')
		});
		const original = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
			if (
				requestPath(input) === '/api/v1/conversations' &&
				requestBody(input, init)?.workspace_id === 'col_456'
			) {
				return Promise.resolve(
					jsonResponse({ ...session, conversation_id: 'chat_2', workspace_id: 'col_456' })
				);
			}
			return original(input, init);
		});
		await renderReady();
		const file = new File(['%PDF-1.7'], 'alloy-study.pdf', { type: 'application/pdf' });
		await browserPage
			.getByLabelText('Choose PDF papers')
			.upload([file, new File(['%PDF-1.7 next'], 'next-study.pdf', { type: 'application/pdf' })]);
		await browserPage.getByRole('button', { name: 'Upload and prepare 2 papers' }).click();
		setPage({
			params: { id: 'col_456' },
			url: new URL('http://localhost/workspaces/col_456/assistant')
		});
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
		finish(jsonResponse(uploadedDocument(file), 200, 'Request failed.'));
		await vi.waitFor(() =>
			expect(
				fetchMock.mock.calls.some(([input]) =>
					requestPath(input).endsWith('/col_123/documents/doc_upload_1/preparation')
				)
			).toBe(true)
		);
		await new Promise(requestAnimationFrame);
		expect(
			fetchMock.mock.calls.filter(([input]) => requestPath(input).endsWith('/documents'))
		).toHaveLength(1);
		await expect.element(browserPage.getByText('alloy-study.pdf')).not.toBeInTheDocument();
		await expect.element(browserPage.getByText('Preparation queued')).not.toBeInTheDocument();
		await expect.element(browserPage.getByRole('button', { name: 'Add papers' })).toBeEnabled();
	});

	it('does not prepare an uploaded paper after the originating account signs out', async () => {
		let finish!: (response: Response) => void;
		const pending = new Promise<Response>((resolve) => {
			finish = resolve;
		});
		installApi({
			uploadDocument: () => pending,
			prepareDocument: (id) => jsonResponse(queuedPreparation(id), 200, 'Request failed.')
		});
		const original = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) =>
			requestPath(input).endsWith('/user-api/v1/logout')
				? Promise.resolve(jsonResponse({}))
				: original(input, init)
		);
		await renderReady();
		const file = new File(['%PDF-1.7'], 'alloy-study.pdf', { type: 'application/pdf' });
		await browserPage.getByLabelText('Choose PDF papers').upload(file);
		await browserPage
			.getByRole('button', { name: 'Upload and prepare 1 paper', exact: true })
			.click();
		await logout();
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeDisabled();
		finish(jsonResponse(uploadedDocument(file), 200, 'Request failed.'));
		await new Promise(requestAnimationFrame);
		await new Promise(requestAnimationFrame);
		expect(
			fetchMock.mock.calls.some(([input]) => requestPath(input).endsWith('/preparation'))
		).toBe(false);
		await expect.element(browserPage.getByText('alloy-study.pdf')).not.toBeInTheDocument();
	});

	it('uploads PDF papers into the current workspace and queues preparation outside Chat', async () => {
		installApi({
			uploadDocument: (file) => jsonResponse(uploadedDocument(file), 200, 'Request failed.'),
			prepareDocument: (documentId) =>
				jsonResponse(queuedPreparation(documentId), 200, 'Request failed.')
		});
		await renderReady();

		const file = new File(['%PDF-1.7 paper content'], 'laser-exposure.pdf', {
			type: 'application/pdf'
		});
		await browserPage.getByLabelText('Choose PDF papers').upload(file);

		await expect.element(browserPage.getByText('laser-exposure.pdf')).toBeInTheDocument();
		await browserPage.getByRole('button', { name: 'Upload and prepare 1 paper' }).click();

		await expect.element(browserPage.getByText('Preparation queued')).toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('link', { name: 'Open workspace progress' }))
			.toHaveAttribute('href', '/workspaces/col_123');
		expect(
			fetchMock.mock.calls.some(
				([input, init]) =>
					requestPath(input as string | URL | Request) ===
						'/api/v1/workspaces/col_123/documents' &&
					requestMethod(input as string | URL | Request, init as RequestInit) === 'POST'
			)
		).toBe(true);
		expect(
			fetchMock.mock.calls.some(
				([input, init]) =>
					requestPath(input as string | URL | Request) ===
						'/api/v1/workspaces/col_123/documents/doc_upload_1/preparation' &&
					requestMethod(input as string | URL | Request, init as RequestInit) === 'POST'
			)
		).toBe(true);
		expect(
			fetchMock.mock.calls.filter(
				([input, init]) =>
					requestPath(input as string | URL | Request).endsWith('/messages') &&
					requestMethod(input as string | URL | Request, init as RequestInit) === 'POST'
			)
		).toHaveLength(0);
	});

	it('keeps upload controls disabled while a paper is being stored', async () => {
		let finishUpload: ((response: Response) => void) | undefined;
		const uploadPending = new Promise<Response>((resolve) => {
			finishUpload = resolve;
		});
		installApi({
			uploadDocument: () => uploadPending,
			prepareDocument: (documentId) =>
				jsonResponse(queuedPreparation(documentId), 200, 'Request failed.')
		});
		await renderReady();

		const file = new File(['%PDF-1.7'], 'pending.pdf', { type: 'application/pdf' });
		await browserPage.getByLabelText('Choose PDF papers').upload(file);
		await browserPage.getByRole('button', { name: 'Upload and prepare 1 paper' }).click();
		await expect
			.element(browserPage.getByRole('button', { name: 'Uploading papers...' }))
			.toBeDisabled();
		await expect.element(browserPage.getByRole('button', { name: 'Add papers' })).toBeDisabled();

		finishUpload?.(jsonResponse(uploadedDocument(file), 200, 'Request failed.'));
		await expect.element(browserPage.getByText('Preparation queued')).toBeInTheDocument();
	});

	it('reports an upload failure beside the paper without hiding the retry path', async () => {
		installApi({
			uploadDocument: () => jsonResponse({}, 200100, 'PDF exceeds the upload limit')
		});
		await renderReady();

		const file = new File(['%PDF-1.7'], 'oversized.pdf', { type: 'application/pdf' });
		await browserPage.getByLabelText('Choose PDF papers').upload(file);
		await browserPage.getByRole('button', { name: 'Upload and prepare 1 paper' }).click();

		await expect.element(browserPage.getByText('Upload failed')).toBeInTheDocument();
		await expect.element(browserPage.getByText(/PDF exceeds the upload limit/)).toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Retry failed paper' }))
			.toBeEnabled();
	});

	it('marks a paper already in the workspace without presenting it as a retryable failure', async () => {
		installApi({
			uploadDocument: () =>
				jsonResponse(
					{ code: 'document_content_already_exists' },
					200204,
					'Document content already exists in this workspace.'
				)
		});
		await renderReady();

		const file = new File(['%PDF-1.7'], 'already-uploaded.pdf', { type: 'application/pdf' });
		await browserPage.getByLabelText('Choose PDF papers').upload(file);
		await browserPage.getByRole('button', { name: 'Upload and prepare 1 paper' }).click();

		await expect
			.element(browserPage.getByText('Already in this workspace', { exact: true }))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Retry failed paper' }))
			.not.toBeInTheDocument();
		await expect
			.element(browserPage.getByText('document content already exists in workspace'))
			.not.toBeInTheDocument();
	});

	it('retries preparation without uploading the paper a second time', async () => {
		let uploadCalls = 0;
		let preparationCalls = 0;
		installApi({
			uploadDocument: (file) => {
				uploadCalls += 1;
				return jsonResponse(uploadedDocument(file), 200, 'Request failed.');
			},
			prepareDocument: (documentId) => {
				preparationCalls += 1;
				return preparationCalls === 1
					? jsonResponse({}, 200205, 'Preparation worker unavailable')
					: jsonResponse(queuedPreparation(documentId), 200, 'Request failed.');
			}
		});
		await renderReady();

		const file = new File(['%PDF-1.7'], 'retry-preparation.pdf', { type: 'application/pdf' });
		await browserPage.getByLabelText('Choose PDF papers').upload(file);
		await browserPage.getByRole('button', { name: 'Upload and prepare 1 paper' }).click();

		await expect
			.element(browserPage.getByText('Uploaded, but preparation could not be queued'))
			.toBeInTheDocument();
		await browserPage.getByRole('button', { name: 'Retry failed paper' }).click();
		await expect.element(browserPage.getByText('Preparation queued')).toBeInTheDocument();
		expect(uploadCalls).toBe(1);
		expect(preparationCalls).toBe(2);
	});

	it('rejects non-PDF attachments before they reach the workspace API', async () => {
		installApi();
		await renderReady();

		const file = new File(['plain text'], 'notes.txt', { type: 'text/plain' });
		await browserPage.getByLabelText('Choose PDF papers').upload(file);

		await expect
			.element(browserPage.getByText('Only PDF papers can be uploaded here.'))
			.toBeInTheDocument();
		expect(
			fetchMock.mock.calls.some(
				([input, init]) =>
					requestPath(input as string | URL | Request) ===
						'/api/v1/workspaces/col_123/documents' &&
					requestMethod(input as string | URL | Request, init as RequestInit) === 'POST'
			)
		).toBe(false);
	});

	it('reviews a document Source context before sending it with the user message', async () => {
		const sourceContext = {
			resource_ref: {
				resource_type: 'source',
				resource_id: 'doc_1:results',
				href: '/workspaces/col_123/documents/doc_1?view=parsed-paper&source_ref=results&page=3'
			},
			workspace_id: 'col_123',
			document_id: 'doc_1',
			document_title: 'Paper A',
			source_kind: 'text_window',
			source_ref: 'results',
			page: 3,
			quote: 'Conductivity improved to 12 mS/cm under EIS.',
			heading_path: 'Results',
			quote_truncated: true
		};
		sessionStorage.setItem(
			'lens.chatSourceContext.researcher_1:col_123',
			JSON.stringify({ contexts: [sourceContext] })
		);
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_source_user', 'user', 'What does this result support?', {
						source_contexts: [sourceContext]
					}),
					message('msg_source_answer', 'assistant', 'It reports a measured conductivity result.')
				],
				pending_approval: null,
				error_code: null
			}
		});

		const composer = await renderReady();
		await expect.element(browserPage.getByText('Paper A', { exact: true })).toBeInTheDocument();
		await expect.element(browserPage.getByText(sourceContext.quote)).not.toBeVisible();
		await browserPage.getByText('Paper A', { exact: true }).click();
		await expect
			.element(browserPage.getByText('Conductivity improved to 12 mS/cm under EIS.'))
			.toBeInTheDocument();
		await expect
			.element(
				browserPage.getByText('Excerpt shortened · open the Source for the complete content')
			)
			.toBeInTheDocument();
		expect(
			fetchMock.mock.calls.filter(
				([input, init]) =>
					requestPath(input as string | URL | Request).endsWith('/messages') &&
					requestMethod(input as string | URL | Request, init as RequestInit) === 'POST'
			)
		).toHaveLength(0);

		await composer.fill('What does this result support?');
		await browserPage.getByRole('button', { name: 'Send' }).click();

		await expect
			.poll(() => {
				const call = fetchMock.mock.calls.find(
					([input, init]) =>
						requestPath(input as string | URL | Request).endsWith('/messages') &&
						requestMethod(input as string | URL | Request, init as RequestInit) === 'POST'
				);
				return call ? requestBody(call[0], call[1]) : null;
			})
			.toEqual({
				message: 'What does this result support?',
				model_connection_id: 'lab-a',
				source_contexts: [sourceContext]
			});
		await expect
			.element(browserPage.getByText('It reports a measured conductivity result.'))
			.toBeInTheDocument();
		await expect.element(browserPage.getByText('Paper A', { exact: true })).toBeInTheDocument();
		await expect.element(browserPage.getByText(sourceContext.quote)).not.toBeVisible();
		await browserPage.getByText('1 cited passage', { exact: true }).click();
		await expect.element(browserPage.getByText(sourceContext.quote)).toBeVisible();
		await expect
			.element(browserPage.getByRole('link', { name: /Paper A/ }))
			.toHaveAttribute('href', sourceContext.resource_ref.href);
		expect(sessionStorage.getItem('lens.chatSourceContext.researcher_1:col_123')).toBeNull();
	});

	it('lets the researcher remove handed-off Source context before sending', async () => {
		sessionStorage.setItem(
			'lens.chatSourceContext.researcher_1:col_123',
			JSON.stringify({
				contexts: [
					{
						resource_ref: {
							resource_type: 'source',
							resource_id: 'doc_1:results',
							href: '/workspaces/col_123/documents/doc_1?source_ref=results'
						},
						workspace_id: 'col_123',
						document_id: 'doc_1',
						document_title: 'Paper A',
						source_kind: 'text_window',
						source_ref: 'results',
						page: 3,
						quote: 'Conductivity improved to 12 mS/cm under EIS.',
						heading_path: 'Results',
						quote_truncated: false
					}
				]
			})
		);
		installApi();

		await renderReady();
		await browserPage.getByText('Paper A', { exact: true }).click();
		await browserPage.getByRole('button', { name: 'Remove source context' }).click();

		await expect.element(browserPage.getByText('Paper A', { exact: true })).not.toBeInTheDocument();
		expect(sessionStorage.getItem('lens.chatSourceContext.researcher_1:col_123')).toBeNull();
	});

	it('handles ordinary conversation without showing capability activity', async () => {
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Hello'),
					message('msg_assistant_1', 'assistant', 'Hello. I can help inspect this workspace.')
				],
				pending_approval: null,
				error_code: null
			}
		});

		await send('Hello');

		await expect
			.element(browserPage.getByText('Hello. I can help inspect this workspace.'))
			.toBeInTheDocument();
		await expect.element(browserPage.getByLabelText('Research activity')).not.toBeInTheDocument();
	});

	it('keeps a bounded final answer visible without reporting it as a failed turn', async () => {
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'resource_budget',
				warnings: ['Some papers remain unread.'],
				messages: [
					message('msg_user_limited', 'user', 'Compare the papers'),
					message(
						'msg_assistant_limited',
						'assistant',
						'The inspected Sources support a preliminary comparison; two papers remain unread.'
					)
				],
				pending_approval: null,
				error_code: null
			}
		});

		await send('Compare the papers');

		await expect
			.element(
				browserPage.getByText(
					'The inspected Sources support a preliminary comparison; two papers remain unread.'
				)
			)
			.toBeInTheDocument();
		await expect
			.element(
				browserPage.getByText(
					'This turn reached its time, tool or model budget. You can continue the unfinished research.'
				)
			)
			.toBeInTheDocument();
		expect(document.querySelector('[role="alert"]')).toBeNull();
		await browserPage.getByRole('button', { name: 'Continue research', exact: true }).click();
		expect(
			fetchMock.mock.calls.some(
				([input, init]) =>
					requestMethod(input, init) === 'POST' &&
					requestBody(input, init)?.message ===
						'Continue the unfinished research from the saved results, keeping my earlier constraints and deferred actions.'
			)
		).toBe(true);
	});

	it.each([
		['completed', 'resource_budget', null, 'Run resource limit reached'],
		[
			'failed',
			null,
			'model_unavailable',
			'The model service is temporarily unavailable. Contact an administrator or try again later.'
		]
	] as const)(
		'restores %s recovery without an execution plan or warnings',
		async (status, reason, errorCode, title) => {
			localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
			installApi({
				trajectory: {
					items: [message('saved-question', 'user', 'Compare the papers')],
					pending_approval: null,
					feedback: [],
					response: {
						task_id: 'saved-response',
						checkpoint_revision: 2,
						started_at: createdAt,
						updated_at: createdAt,
						status,
						completion_reason: reason,
						error_code: errorCode,
						warnings: [],
						message_id: null,
						message_created_at: null,
						content: '',
						progress: { phase: 'waiting' },
						checkpoint_message_id: 'saved-question'
					}
				}
			});
			await renderReady();
			await expect.element(browserPage.getByText(title, { exact: true })).toBeVisible();
			await expect
				.element(browserPage.getByRole('button', { name: 'Continue research' }))
				.toBeEnabled();
		}
	);


	for (const embedded of [false, true]) {
		it.each([320, 768, 1024, 1440])(
			`keeps a failure and its action inside the conversation at %spx (embedded=${embedded})`,
			async (width) => {
				await browserPage.viewport(width, 900);
				try {
					localStorage.setItem(
						`lens.chatSession.researcher_1:col_123${embedded ? ':documents' : ''}`,
						session.conversation_id
					);
					installApi({
						trajectory: {
							items: [message('question', 'user', 'Compare the tensile conditions.')],
							feedback: [],
							pending_approval: null,
							response: {
								task_id: 'failed-response',
								checkpoint_revision: 1,
								status: 'failed',
								error_code: 'provider_timeout',
								started_at: createdAt,
								updated_at: createdAt,
								completion_reason: null,
								warnings: [],
								content: 'The reported test temperatures differ.',
								message_id: 'partial',
								message_created_at: createdAt,
								progress: { phase: 'terminal' },
								checkpoint_message_id: 'question'
							}
						}
					});
					render(Conversation, { embedded });
					const notice = browserPage.getByTestId('turn-notice');
					await expect.element(notice).toBeVisible();
					await expect
						.element(notice.getByRole('button', { name: 'Continue research' }))
						.toBeEnabled();
					const bounds = notice.element().getBoundingClientRect();
					expect(bounds.left).toBeGreaterThanOrEqual(0);
					expect(bounds.right).toBeLessThanOrEqual(width);
					expect(notice.element().scrollWidth).toBeLessThanOrEqual(Math.ceil(bounds.width));
				} finally {
					await browserPage.viewport(1280, 720);
				}
			}
		);

		for (const locale of ['en', 'zh'] as const) {
			it(`keeps session load failures in the conversation area (embedded=${embedded}, locale=${locale})`, async () => {
				language.set(locale);
				installApi();
				const fallback = fetchMock.getMockImplementation()!;
				let failed = true;
				fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
					if (
						failed &&
						requestPath(input) === '/api/v1/conversations' &&
						requestMethod(input, init) === 'POST'
					)
						return Promise.reject(new TypeError('Offline'));
					return fallback(input, init);
				});
				render(Conversation, { embedded });
				await expect
					.element(browserPage.getByRole('alert'))
					.toHaveTextContent(locale === 'en' ? 'Conversation could not be loaded' : '对话加载失败');
				expect(document.querySelector('.message-list [role="alert"]')).not.toBeNull();
				expect(document.querySelector('.welcome-state')).toBeNull();
				failed = false;
				await browserPage
					.getByRole('button', { name: locale === 'en' ? 'Retry conversation' : '重试加载会话' })
					.click();
				await expect
					.element(
						browserPage.getByLabelText(locale === 'en' ? 'Message' : '消息', { exact: true })
					)
					.toBeEnabled();
				await expect.element(browserPage.getByRole('alert')).not.toBeInTheDocument();
			});

			it.each([false, true])(
				`localizes a service failure before a snapshot exists (embedded=${embedded}, locale=${locale}, recovery unavailable=%s)`,
				async (unavailable) => {
					language.set(locale);
					installApi();
					const fallback = fetchMock.getMockImplementation()!;
					let submitted = false;
					fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
						if (requestPath(input).endsWith('/messages') && requestMethod(input, init) === 'POST') {
							submitted = true;
							return Promise.resolve(
								new Response(
									'event: error\ndata: {"code":"provider_timeout","message":"Provider timeout details"}\n\n',
									{ headers: { 'Content-Type': 'text/event-stream' } }
								)
							);
						}
						if (submitted && unavailable && requestPath(input).endsWith('/messages'))
							return Promise.reject(new TypeError('Offline'));
						return fallback(input, init);
					});
					render(Conversation, { embedded });
					const composer = browserPage.getByLabelText(locale === 'en' ? 'Message' : '消息', {
						exact: true
					});
					await expect.element(composer).toBeEnabled();
					await composer.fill('Compare the tensile conditions.');
					await browserPage
						.getByRole('button', { name: locale === 'en' ? 'Send' : '发送', exact: true })
						.click();
					await expect
						.element(browserPage.getByTestId(unavailable ? 'research-recovery' : 'turn-notice'))
						.toHaveTextContent(
							locale === 'en' ? 'The model service timed out.' : '模型服务响应超时'
						);
					expect(document.querySelectorAll('[role="alert"]')).toHaveLength(1);
				}
			);

			for (const restored of [false, true]) {
				it.each([
					['failed', 'provider_timeout', 'The model service timed out.', '模型服务响应超时'],
					[
						'failed',
						'model_unavailable',
						'The model service is temporarily unavailable.',
						'模型服务暂时不可用'
					],
					['interrupted', null, 'The response could not be completed.', '回复暂时未完成']
				] as const)(
					`preserves the specific %s / %s reason (embedded=${embedded}, locale=${locale}, restored=${restored})`,
					async (status, errorCode, english, chinese) => {
						language.set(locale);
						if (restored)
							localStorage.setItem(
								`lens.chatSession.researcher_1:col_123${embedded ? ':documents' : ''}`,
								session.conversation_id
							);
						const items = [
							message('saved-question', 'user', 'Compare the tensile conditions.'),
							message('unfinished-read', 'assistant', '', {
								tool_calls: [
									{ tool_call_id: 'read-1', name: 'read_source', arguments: {}, position: 0 }
								]
							})
						];
						const partial = 'The test temperatures have not yet been checked.';
						const response: TaskSnapshot = {
							task_id: 'failed-response',
							checkpoint_revision: 3,
							started_at: createdAt,
							updated_at: createdAt,
							status,
							completion_reason: null,
							error_code: errorCode,
							warnings: [],
							message_id: 'partial-answer',
							message_created_at: createdAt,
							content: partial,
							progress: { phase: 'terminal' },
							checkpoint_message_id: 'saved-question'
						};
						installApi({
							trajectory: { items, pending_approval: null, feedback: [], response },
							messageTurn:
								status === 'failed'
									? {
											status,
											completion_reason: null,
											error_code: errorCode,
											warnings: [],
											pending_approval: null,
											messages: [...items, message('partial-answer', 'assistant', partial)]
										}
									: undefined
						});
						if (!restored && status === 'interrupted') {
							const fallback = fetchMock.getMockImplementation()!;
							fetchMock.mockImplementation((input: string | URL | Request, init?: RequestInit) => {
								if (
									requestPath(input).endsWith('/messages') &&
									requestMethod(input, init) === 'POST'
								)
									return Promise.resolve(
										new Response(`event: snapshot\ndata: ${JSON.stringify(response)}\n\n`, {
											headers: { 'Content-Type': 'text/event-stream' }
										})
									);
								return fallback(input, init);
							});
						}
						render(Conversation, { embedded });
						const composer = browserPage.getByLabelText(locale === 'en' ? 'Message' : '消息', {
							exact: true
						});
						await expect.element(composer).toBeEnabled();
						if (!restored) {
							await composer.fill('Compare the tensile conditions.');
							await browserPage
								.getByRole('button', { name: locale === 'en' ? 'Send' : '发送', exact: true })
								.click();
						}
						const notice = browserPage.getByTestId('turn-notice');
						await expect.element(notice).toHaveTextContent(locale === 'en' ? english : chinese);
						await expect.element(browserPage.getByText(partial)).toBeVisible();
						if (status === 'interrupted') {
							await expect
								.element(
									notice.getByRole('button', {
										name: locale === 'en' ? 'Continue research' : '继续研究'
									})
								)
								.toBeEnabled();
						} else {
							expect(document.querySelector('[data-testid="turn-notice"] button')).toBeNull();
						}
						expect(document.querySelectorAll('[role="alert"]')).toHaveLength(1);
						expect(document.querySelectorAll('[data-testid="research-recovery"]')).toHaveLength(0);
						expect(notice.element().textContent).not.toContain('researchAgent.');
						expect(document.querySelectorAll('.retained-results')).toHaveLength(1);
						expect(document.querySelector('.message-list')!.contains(notice.element())).toBe(true);
					}
				);
			}
		}
	}

	it('allows a second question after the first turn is persisted', async () => {
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_user_repeat', 'user', 'First question'),
					message('msg_assistant_repeat', 'assistant', 'First answer')
				],
				pending_approval: null,
				error_code: null
			}
		});

		const composer = await renderReady();
		await send('First question', composer);
		await expect.element(browserPage.getByText('First answer')).toBeInTheDocument();
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeEnabled();
		await send('Follow-up question', composer);
		await expect.element(browserPage.getByText('First answer')).toBeInTheDocument();
		expect(
			fetchMock.mock.calls.filter(
				([input, init]) =>
					requestPath(input as string | URL | Request).endsWith('/messages') &&
					requestMethod(input as string | URL | Request, init as RequestInit) === 'POST'
			)
		).toHaveLength(2);
	});

	it.each([
		['completed', 'completed', 'Completed'],
		['approval_required', 'awaiting_approval', 'Waiting for approval'],
		['completed', 'waiting_for_clarification', 'Needs clarification'],
		['completed', 'scientific_refusal', 'Insufficient support'],
		['failed', 'technical_failure', 'Technical failure']
	] as const)(
		'keeps the %s / %s plan visible after the turn and after reopening',
		async (status, planStatus, label) => {
			const pending = status === 'approval_required' ? pendingCall() : null;
			const items = [message('plan-question', 'user', 'Compare the tensile conditions.')];
			if (pending) {
				items.push(
					message(pending.assistant_message_id, 'assistant', '', {
						tool_calls: [
							{
								tool_call_id: pending.tool_call_id,
								name: pending.name,
								arguments: pending.arguments,
								position: 0
							}
						]
					})
				);
			} else {
				items.push(
					message(
						'plan-answer',
						'assistant',
						'The temperature must be specified for this comparison.'
					)
				);
			}
			const executionPlan = {
				plan_id: 'plan-1',
				plan_version: 4,
				status: planStatus,
				steps: [
					{
						step_id: 'temperature',
						action: 'Check the reported tensile temperature',
						status: 'blocked' as const
					}
				]
			};
			const turn: AgentTurn = {
				status,
				completion_reason: status === 'completed' ? 'model_answer' : null,
				warnings: [],
				messages: items,
				pending_approval: pending,
				error_code: status === 'failed' ? 'permission_write_denied' : null,
				execution_plan: executionPlan
			};
			installApi({ messageTurn: turn });
			const screen = render(Page);
			const composer = browserPage.getByLabelText('Message', { exact: true });
			await expect.element(composer).toBeEnabled();
			await send('Compare the tensile conditions.', composer);
			const plan = browserPage.getByTestId('progress-plan');
			await expect.element(plan).toHaveTextContent(label);
			await expect.element(plan).toHaveTextContent('Check the reported tensile temperature');
			expect(document.querySelectorAll('[data-testid="progress-plan"]')).toHaveLength(1);
			expect(document.querySelector('.progress-current')).toBeNull();
			await screen.unmount();
			installApi({
				trajectory: {
					items,
					pending_approval: pending,
					feedback: [],
					response: {
						task_id: 'response-plan',
						checkpoint_revision: 5,
						started_at: createdAt,
						updated_at: createdAt,
						status,
						message_id: null,
						message_created_at: null,
						content: '',
						progress: { phase: 'terminal', execution_plan: executionPlan },
						checkpoint_message_id: items.at(-1)!.message_id,
						completion_reason: turn.completion_reason,
						error_code: turn.error_code,
						warnings: []
					}
				}
			});
			render(Page);
			await expect.element(plan).toHaveTextContent(label);
			expect(document.querySelectorAll('[data-testid="progress-plan"]')).toHaveLength(1);
			expect(document.querySelector('.progress-current')).toBeNull();
		}
	);

	it('shows assistant text before the persisted turn finishes streaming', async () => {
		installApi({
			messageDeltas: ['Partial answer', ' complete.'],
			messageDelayMs: 100,
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_user_stream', 'user', 'Begin'),
					message('msg_assistant_stream', 'assistant', 'Partial answer complete.')
				],
				pending_approval: null,
				error_code: null
			}
		});

		const composer = await renderReady();
		await composer.fill('Begin');
		await browserPage.getByRole('button', { name: 'Send' }).click();

		await expect
			.element(browserPage.getByText('Partial answer', { exact: true }))
			.toBeInTheDocument();
		await expect.element(browserPage.getByText('Partial answer complete.')).toBeInTheDocument();
		const post = fetchMock.mock.calls.find(
			([input, init]) =>
				requestPath(input as string | URL | Request).endsWith('/messages') &&
				requestMethod(input as string | URL | Request, init as RequestInit) === 'POST'
		);
		expect(new Headers(post?.[1]?.headers).get('Accept')).toBe('text/event-stream');
	});

	it('shows the active paper fragment during streamed reading and clears progress when the answer finishes', async () => {
		installApi();
		const composer = await renderReady();
		const encoder = new TextEncoder();
		let output!: ReadableStreamDefaultController<Uint8Array>;
		const body = new ReadableStream<Uint8Array>({
			start(controller) {
				output = controller;
			}
		});
		fetchMock.mockResolvedValueOnce(
			new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
		);
		await composer.fill('Check the heat-treatment evidence');
		await browserPage.getByRole('button', { name: 'Send' }).click();
		const progress = browserPage.getByTestId('research-progress');
		try {
			const question = message('reading-question', 'user', 'Check the heat-treatment evidence');
			const navigation = message('navigation', 'tool', '', {
				tool_call_id: 'search-1',
				tool_result: {
					tool_call_id: 'search-1',
					status: 'succeeded',
					data: {
						matches: [
							{
								document_id: 'paper-1',
								document_title: 'Ti6Al4V treatment study',
								source_ref: 'source-results',
								page: 7,
								heading_path: '3.4 Tensile properties',
								content: 'Elongation depends on the annealing condition.'
							}
						]
					},
					resource_refs: [],
					warnings: [],
					error_code: null,
					error_message: null
				}
			});
			const reading = message('reading', 'assistant', '', {
				tool_calls: [
					{
						tool_call_id: 'read-1',
						name: 'read_source',
						position: 0,
						arguments: {
							document_id: 'paper-1',
							source_ref: 'source-results',
							source_kind: 'text_window'
						}
					}
				]
			});
			const trajectory = {
				items: [question, navigation, reading],
				feedback: [],
				pending_approval: null,
				running: true
			};
			output.enqueue(encoder.encode(`event: trajectory\ndata: ${JSON.stringify(trajectory)}\n\n`));
			const currentReading = browserPage.getByTestId('current-reading');
			await expect.element(currentReading).toHaveTextContent('Reading');
			await expect.element(currentReading).toHaveTextContent('Ti6Al4V treatment study');
			await expect.element(currentReading).toHaveTextContent('Page 7');
			await expect.element(currentReading).toHaveTextContent('3.4 Tensile properties');
			await expect
				.element(currentReading)
				.toHaveTextContent('Elongation depends on the annealing condition.');
			const received = message('read-result', 'tool', '', {
				tool_call_id: 'read-1',
				tool_result: {
					tool_call_id: 'read-1',
					status: 'succeeded',
					data: {
						document_id: 'paper-1',
						source_ref: 'source-results',
						page: 7,
						heading_path: '3.4 Tensile properties',
						content: 'The full result distinguishes each treatment condition.'
					},
					resource_refs: [],
					warnings: [],
					error_code: null,
					error_message: null
				}
			});
			output.enqueue(
				encoder.encode(
					`event: trajectory\ndata: ${JSON.stringify({ ...trajectory, items: [...trajectory.items, received] })}\n\n`
				)
			);
			await expect.element(currentReading).toHaveTextContent('Latest retrieved content');
			await expect
				.element(currentReading)
				.toHaveTextContent('The full result distinguishes each treatment condition.');
			for (const elapsed of [15000, 30000]) {
				output.enqueue(
					encoder.encode(
						`event: progress\ndata: ${JSON.stringify({
							phase: 'waiting',
							cycle_index: 2,
							executed_tool_count: 5,
							elapsed_ms: elapsed
						})}\n\n`
					)
				);
				await expect.element(progress).toHaveTextContent('Waiting for the research model');
				await expect.element(progress).toHaveTextContent(`${elapsed / 1000}s`);
			}
			const turn: AgentTurn = {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message(
						'msg_wait_answer',
						'assistant',
						'The evidence needs separate HT and HIP comparisons.'
					)
				],
				pending_approval: null,
				error_code: null
			};
			output.enqueue(encoder.encode(`event: turn\ndata: ${JSON.stringify(turn)}\n\n`));
		} finally {
			output.close();
		}
		await expect.element(progress).not.toBeInTheDocument();
		await expect
			.element(browserPage.getByText('The evidence needs separate HT and HIP comparisons.'))
			.toBeInTheDocument();
	});

	it('preserves a researcher-expanded activity while the next answer streams', async () => {
		installApi({
			trajectory: {
				feedback: [],
				items: [
					message('msg_call_1', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: 'call_read_1',
								name: 'query_published_findings',
								arguments: { query: 'energy input' },
								position: 0
							}
						]
					}),
					message('msg_result_1', 'tool', '', {
						tool_call_id: 'call_read_1',
						tool_result: {
							tool_call_id: 'call_read_1',
							status: 'succeeded',
							data: { finding_count: 2, evidence_count: 8 },
							resource_refs: [],
							warnings: [],
							error_code: null,
							error_message: null
						}
					})
				],
				pending_approval: null
			},
			messageDeltas: ['Following up', ' with source context.'],
			messageDelayMs: 100,
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_user_stream', 'user', 'Explain the first finding'),
					message('msg_assistant_stream', 'assistant', 'Following up with source context.')
				],
				pending_approval: null,
				error_code: null
			}
		});
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);

		const composer = await renderReady();
		const activity = document.querySelector<HTMLDetailsElement>(
			'[data-testid="research-activity"]'
		);
		expect(activity?.open).toBe(false);
		activity?.querySelector<HTMLElement>('summary')?.click();
		expect(activity?.open).toBe(true);

		await composer.fill('Explain the first finding');
		await browserPage.getByRole('button', { name: 'Send' }).click();

		await expect
			.element(browserPage.getByText('Following up', { exact: true }))
			.toBeInTheDocument();
		expect(activity?.open).toBe(true);
		await expect
			.element(browserPage.getByText('Following up with source context.', { exact: true }))
			.toBeInTheDocument();
		expect(activity?.open).toBe(true);
	});

	it('renders a read capability result separately from the final answer', async () => {
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'What findings are available?'),
					message('msg_call_1', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: 'call_read_1',
								name: 'query_published_findings',
								arguments: { query: 'energy input' },
								position: 0
							}
						]
					}),
					message('msg_result_1', 'tool', '', {
						tool_call_id: 'call_read_1',
						tool_result: {
							tool_call_id: 'call_read_1',
							status: 'succeeded',
							data: { finding_count: 2, evidence_count: 8 },
							resource_refs: [
								{
									resource_type: 'finding',
									resource_id: 'finding_1',
									href: '/workspaces/col_123/objectives/obj_1?finding_id=finding_1'
								}
							],
							warnings: [],
							error_code: null,
							error_message: null
						}
					}),
					message('msg_assistant_2', 'assistant', 'Two published findings address this question.')
				],
				pending_approval: null,
				error_code: null
			}
		});

		await send('What findings are available?');

		await expect.element(browserPage.getByTestId('research-activity')).toBeInTheDocument();
		const activity = document.querySelector<HTMLDetailsElement>(
			'[data-testid="research-activity"]'
		);
		expect(document.querySelectorAll('[data-testid="research-activity"]')).toHaveLength(1);
		expect(activity?.open).toBe(false);
		activity?.querySelector<HTMLElement>('summary')?.click();
		await expect
			.element(browserPage.getByText('Published findings completed', { exact: true }))
			.toBeVisible();
		await expect.element(browserPage.getByText('2 findings · 8 evidence records')).toBeVisible();
		await expect
			.element(browserPage.getByRole('link', { name: 'Open finding' }))
			.toHaveAttribute('href', '/workspaces/col_123/objectives/obj_1?finding_id=finding_1');
		await expect
			.element(browserPage.getByText('Two published findings address this question.'))
			.toBeInTheDocument();
	});

	it('keeps a persisted tool request visible while its result is pending', async () => {
		installApi({
			trajectory: {
				feedback: [],
				items: [
					message('msg_call_1', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: 'call_read_1',
								name: 'query_published_findings',
								arguments: { query: 'energy input' },
								position: 0
							}
						]
					})
				],
				pending_approval: null
			}
		});
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);

		render(Page);
		await expect.element(browserPage.getByTestId('research-recovery')).toBeVisible();
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeDisabled();

		await expect.element(browserPage.getByTestId('research-activity')).toBeInTheDocument();
		await expect
			.element(browserPage.getByText('Research action prepared', { exact: true }))
			.toBeVisible();
		await expect
			.element(browserPage.getByText('Published findings', { exact: true }))
			.toBeVisible();
	});

	it('opens routine research activity when a warning needs review', async () => {
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Check the published findings'),
					message('msg_call_1', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: 'call_read_1',
								name: 'query_published_findings',
								arguments: {},
								position: 0
							}
						]
					}),
					message('msg_result_1', 'tool', '', {
						tool_call_id: 'call_read_1',
						tool_result: {
							tool_call_id: 'call_read_1',
							status: 'succeeded',
							data: { finding_count: 2, evidence_count: 8 },
							resource_refs: [],
							warnings: ['One paper used a different heat treatment.'],
							error_code: null,
							error_message: null
						}
					})
				],
				pending_approval: null,
				error_code: null
			}
		});

		await send('Check the published findings');

		await expect.element(browserPage.getByTestId('research-activity')).toBeInTheDocument();
		const activity = document.querySelector<HTMLDetailsElement>(
			'[data-testid="research-activity"]'
		);
		expect(activity?.open).toBe(true);
		await expect
			.element(browserPage.getByText('One paper used a different heat treatment.'))
			.toBeVisible();
	});

	it('shows one complete published finding and its linked evidence count', async () => {
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Review this finding'),
					message('msg_call_1', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: 'call_finding_1',
								name: 'inspect_published_finding',
								arguments: {
									objective_id: 'obj_1',
									analysis_version: 2,
									finding_id: 'finding_1'
								},
								position: 0
							}
						]
					}),
					message('msg_result_1', 'tool', '', {
						tool_call_id: 'call_finding_1',
						tool_result: {
							tool_call_id: 'call_finding_1',
							status: 'succeeded',
							data: {
								finding: { statement: 'Higher energy input reduced elongation.' },
								evidence_total: 3
							},
							resource_refs: [],
							warnings: [],
							error_code: null,
							error_message: null
						}
					}),
					message('msg_assistant_2', 'assistant', 'The conclusion is ready for source review.')
				],
				pending_approval: null,
				error_code: null
			}
		});

		await send('Review this finding');

		await expect
			.element(browserPage.getByText('Finding and evidence review completed'))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByText('Complete finding · 3 linked evidence records'))
			.toBeInTheDocument();
	});

	it('shows the canonical research process without technical recovery details', async () => {
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'How far has the workspace analysis progressed?'),
					message('msg_call_1', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: 'call_process_1',
								name: 'inspect_research_process',
								arguments: {},
								position: 0
							}
						]
					}),
					message('msg_result_1', 'tool', '', {
						tool_call_id: 'call_process_1',
						tool_result: {
							tool_call_id: 'call_process_1',
							status: 'succeeded',
							data: {
								process: {
									status: 'running',
									current_step: 'research_scope_screening',
									summary: 'Screening paper Sources for research themes.',
									progress_percent: 72,
									document_progress: { current: 3, total: 10 },
									active_document: {
										document_id: 'paper-3',
										title: 'LPBF process review'
									},
									steps: [
										{ step_id: 'source_understanding', status: 'completed' },
										{ step_id: 'paper_classification', status: 'completed' },
										{ step_id: 'research_scope_screening', status: 'running' },
										{ step_id: 'objective_formation', status: 'queued' }
									],
									failures: []
								}
							},
							resource_refs: [
								{
									resource_type: 'workspace',
									resource_id: 'col_123',
									href: '/workspaces/col_123'
								}
							],
							warnings: [],
							error_code: null,
							error_message: null
						}
					}),
					message('msg_assistant_2', 'assistant', 'The workspace is currently being screened.')
				],
				pending_approval: null,
				error_code: null
			}
		});

		await send('How far has the workspace analysis progressed?');

		await expect
			.element(browserPage.getByText('Literature analysis progress', { exact: true }))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByText('Literature analysis is in progress.'))
			.toBeInTheDocument();
		await expect.element(browserPage.getByText('Prepare paper contents')).toBeInTheDocument();
		await expect.element(browserPage.getByText('Assess paper type and role')).toBeInTheDocument();
		await expect
			.element(browserPage.getByText('Identify materials, variables, and results'))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByText('Synthesize candidate research questions'))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByText('LPBF process review · paper 3 of 10'))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByText('Screening paper Sources for research themes.'))
			.not.toBeInTheDocument();
		await expect.element(browserPage.getByText(/retry|window/i)).not.toBeInTheDocument();
	});

	it('renders a queued capability as started with a traceable resource', async () => {
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Start understanding these papers'),
					message('msg_call_1', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: 'call_queued_1',
								name: 'start_research_process',
								arguments: {},
								position: 0
							}
						]
					}),
					message('msg_result_1', 'tool', '', {
						tool_call_id: 'call_queued_1',
						tool_result: {
							tool_call_id: 'call_queued_1',
							status: 'queued',
							data: {},
							resource_refs: [
								{
									resource_type: 'pipeline_run',
									resource_id: 'run_1',
									href: '/workspaces/col_123'
								}
							],
							warnings: [],
							error_code: null,
							error_message: null
						}
					}),
					message('msg_assistant_2', 'assistant', 'The analysis has started.')
				],
				pending_approval: null,
				error_code: null
			}
		});

		await send('Start understanding these papers');

		await expect.element(browserPage.getByText('Literature analysis started')).toBeInTheDocument();
		await expect.element(browserPage.getByText('In progress')).toBeInTheDocument();
		await expect
			.element(browserPage.getByText('Run queued. You can continue while it executes.'))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('link', { name: 'Open literature analysis' }))
			.toHaveAttribute('href', '/workspaces/col_123');
	});

	it('shows objective drafts as proposals without creating Core records', async () => {
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Suggest objectives'),
					message('msg_call_1', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: 'call_draft_1',
								name: 'propose_objective_drafts',
								arguments: { question: 'energy input effects' },
								position: 0
							}
						]
					}),
					message('msg_result_1', 'tool', '', {
						tool_call_id: 'call_draft_1',
						tool_result: {
							tool_call_id: 'call_draft_1',
							status: 'succeeded',
							data: {
								draft_count: 1,
								drafts: [
									{
										question: 'How does energy input affect grain morphology?',
										variables: ['energy input'],
										outcomes: ['grain morphology'],
										support_status: 'workspace_supported'
									}
								]
							},
							resource_refs: [],
							warnings: [],
							error_code: null,
							error_message: null
						}
					}),
					message('msg_assistant_2', 'assistant', 'I found one focused candidate for review.')
				],
				pending_approval: null,
				error_code: null
			}
		});

		await send('Suggest objectives');

		await expect
			.element(browserPage.getByText('How does energy input affect grain morphology?'))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByText('Proposal context: workspace_supported'))
			.toBeInTheDocument();
		expect(document.querySelectorAll('[data-testid="research-artifact"]')).toHaveLength(1);
		expect(
			fetchMock.mock.calls.some(([input]) =>
				requestPath(input as string | URL | Request).includes('/objectives')
			)
		).toBe(false);
	});

	it('shows experiment drafts alongside complete tables and bounded Source reads', async () => {
		installApi({
			messageTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Inspect this table and draft the paper experiment'),
					message('msg_call_table', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{ tool_call_id: 'call_table', name: 'inspect_table', arguments: {}, position: 0 }
						]
					}),
					message('msg_result_table', 'tool', '', {
						tool_call_id: 'call_table',
						tool_result: {
							...baseToolResult('call_table'),
							data: {
								data_row_count: 2,
								column_count: 3,
								table_markdown:
									'| Condition | Result | Unit |\n| --- | --- | --- |\n| P150 | 82 | % |'
							}
						}
					}),
					message('msg_call_source', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{ tool_call_id: 'call_source', name: 'read_source', arguments: {}, position: 0 }
						]
					}),
					message('msg_result_source', 'tool', '', {
						tool_call_id: 'call_source',
						tool_result: {
							...baseToolResult('call_source'),
							data: {
								source_ref: 'results_4',
								content: 'The P150 condition reached 82% elongation.',
								content_truncated: true,
								next_offset: 8
							}
						}
					}),
					message('msg_call_draft', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: 'call_draft',
								name: 'propose_paper_experiment_draft',
								arguments: {},
								position: 0
							}
						]
					}),
					message('msg_result_draft', 'tool', '', {
						tool_call_id: 'call_draft',
						tool_result: {
							...baseToolResult('call_draft'),
							data: {
								draft_id: 'experiment_draft_1',
								draft_digest: 'a'.repeat(64),
								status: 'pending_approval',
								published: false,
								requires_user_approval: true,
								draft: {
									experiments: [
										{
											label: 'P150 tensile result',
											scope_description: 'Reported elongation for the P150 condition.',
											measurements: [
												{
													measurement_key: 'elongation-p150',
													outcome: 'elongation',
													value: 82,
													unit: '%',
													source_labels: ['S001']
												}
											],
											source_labels: ['S001']
										}
									],
									source_labels: ['S001'],
									unresolved_issues: []
								}
							},
							resource_refs: [
								{
									resource_type: 'paper_experiment_draft',
									resource_id: 'experiment_draft_1',
									href: '/workspaces/col_123/documents/doc_1?view=paper-experiment-draft'
								}
							]
						}
					})
				],
				pending_approval: null,
				error_code: null
			}
		});

		await send('Inspect this table and draft the paper experiment');

		await expect.element(browserPage.getByText('Complete Source table')).toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('cell', { name: 'P150', exact: true }))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('cell', { name: '82', exact: true }))
			.toBeInTheDocument();
		await expect.element(browserPage.getByText('Complete Source content')).toBeInTheDocument();
		await expect
			.element(browserPage.getByText('The P150 condition reached 82% elongation.'))
			.toBeInTheDocument();
		await expect
			.element(
				browserPage.getByText(
					'This Source is bounded; ask the Agent to continue from the returned offset before treating it as complete.'
				)
			)
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('heading', { name: 'PaperExperiment draft completed' }))
			.toBeInTheDocument();
		expect(
			document.querySelector(
				'a[href="/workspaces/col_123/documents/doc_1?view=paper-experiment-draft"]'
			)
		).not.toBeNull();
	});

	it('uses the research-plan approval boundary and wording', async () => {
		const call = pendingCall({
			tool_call_id: 'call_plan',
			name: 'create_research_plan',
			arguments: {
				objective_id: 'obj_1',
				title: 'Validate the preheat effect',
				source_snapshots: [{ finding_id: 'finding_1', analysis_version: 2 }]
			}
		});
		installApi({
			messageTurn: {
				status: 'approval_required',
				completion_reason: null,
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Save the research plan'),
					message('msg_call_plan', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call,
				error_code: null
			}
		});

		await send('Save the research plan');

		await expect
			.element(browserPage.getByText('Save research plan', { exact: true }))
			.toBeInTheDocument();
		await expect
			.element(
				browserPage.getByText(
					'Persist this research-plan draft only after checking its Finding and Evidence snapshots. The saved plan remains a researcher-reviewable draft.'
				)
			)
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Approve and save research plan' }))
			.toBeInTheDocument();
	});

	it('shows exact write arguments and blocks new messages while approval is pending', async () => {
		const call = pendingCall();
		installApi({
			messageTurn: {
				status: 'approval_required',
				completion_reason: null,
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Create the grain objective'),
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call,
				error_code: null
			}
		});

		await send('Create the grain objective');

		await expect
			.element(browserPage.getByRole('heading', { name: 'Approval required' }))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByText('How does energy input affect grain morphology?'))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByText('energy input', { exact: true }))
			.toBeInTheDocument();
		expect(document.querySelectorAll('[data-testid="research-activity"]')).toHaveLength(0);
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeDisabled();
		await expect.element(browserPage.getByRole('button', { name: 'Reject' })).toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Approve and create' }))
			.toBeInTheDocument();
	});

	it('shows exact finding feedback before recording the human review', async () => {
		const call = pendingCall({
			name: 'record_finding_feedback',
			arguments: {
				objective_id: 'obj_1',
				analysis_version: 2,
				finding_id: 'finding_1',
				review_status: 'partial',
				issue_type: 'overclaim',
				note: 'The direction is supported, but the wording is too broad.'
			}
		});
		installApi({
			messageTurn: {
				status: 'approval_required',
				completion_reason: null,
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Record this as partly correct'),
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call,
				error_code: null
			}
		});

		await send('Record this as partly correct');

		await expect
			.element(browserPage.getByText('Finding feedback', { exact: true }))
			.toBeInTheDocument();
		await expect.element(browserPage.getByText('partial', { exact: true })).toBeInTheDocument();
		await expect.element(browserPage.getByText('overclaim', { exact: true })).toBeInTheDocument();
		await expect
			.element(browserPage.getByText('The direction is supported, but the wording is too broad.'))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Approve and record review' }))
			.toBeInTheDocument();
	});

	it('shows the complete finding revision before reusing the human curation path', async () => {
		const revisedStatement =
			'For the reported conditions, higher energy input was associated with lower elongation.';
		const call = pendingCall({
			name: 'curate_finding',
			arguments: {
				objective_id: 'obj_1',
				analysis_version: 2,
				finding_id: 'finding_1',
				curated_status: 'limited',
				curated_finding: {
					workspace_id: 'col_123',
					objective_id: 'obj_1',
					analysis_version: 2,
					finding_id: 'finding_1',
					statement: revisedStatement,
					paper_contributions: [{ document_id: 'doc_1', supporting_evidence_ids: ['ev_1'] }]
				},
				note: 'Narrowed the conclusion to the reported conditions.'
			}
		});
		installApi({
			messageTurn: {
				status: 'approval_required',
				completion_reason: null,
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Narrow this conclusion'),
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call,
				error_code: null
			}
		});

		await send('Narrow this conclusion');

		await expect
			.element(browserPage.getByText('Finding curation', { exact: true }))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByText(revisedStatement, { exact: false }))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Approve and save revision' }))
			.toBeInTheDocument();
	});

	it('shows the exact evidence-backed Finding before publishing a new version', async () => {
		const statement = 'Higher temperature is associated with greater strength.';
		const call = pendingCall({
			name: 'create_finding_version',
			arguments: {
				objective_id: 'obj_1',
				source_analysis_version: 2,
				statement,
				assertion_strength: 'associative',
				supporting_evidence_ids: ['evidence_1'],
				contradicting_evidence_ids: [],
				context_evidence_ids: ['evidence_2'],
				condition_boundary_evidence_ids: ['evidence_2'],
				limitations: ['Only one paper directly supports this conclusion.'],
				parent_finding_id: null,
				abstention_reason: null
			}
		});
		installApi({
			messageTurn: {
				status: 'approval_required',
				completion_reason: null,
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Create this conclusion'),
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call,
				error_code: null
			}
		});

		await send('Create this conclusion');

		await expect
			.element(browserPage.getByText('Finding authoring', { exact: true }))
			.toBeInTheDocument();
		await expect.element(browserPage.getByText(statement, { exact: true })).toBeInTheDocument();
		await expect
			.element(browserPage.getByText('evidence_1', { exact: true }))
			.not.toBeInTheDocument();
		await expect
			.element(
				browserPage.getByText(
					'Publish this conclusion as a new immutable analysis version. The current system result will remain unchanged.'
				)
			)
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Approve and publish Finding' }))
			.toBeInTheDocument();
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeDisabled();
	});

	it('requires approval to save the exact reviewed experiment draft', async () => {
		const call = pendingCall({
			name: 'create_paper_experiment_revision',
			arguments: { draft_id: 'experiment_draft_1', draft_digest: 'a'.repeat(64) }
		});
		installApi({
			messageTurn: {
				status: 'approval_required',
				completion_reason: null,
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Save the reviewed paper experiment'),
					message('msg_call_write', 'assistant', '', {
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call,
				error_code: null
			}
		});

		await send('Save the reviewed paper experiment');

		await expect
			.element(browserPage.getByText('PaperExperiment revision', { exact: true }))
			.toBeInTheDocument();
		await expect
			.element(
				browserPage.getByText(
					'Save the reviewed PaperExperiment revision and its Objective Selection. This creates no Finding.'
				)
			)
			.toBeInTheDocument();
		await expect
			.element(
				browserPage.getByRole('button', { name: 'Approve and save PaperExperiment revision' })
			)
			.toBeInTheDocument();
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeDisabled();
	});

	it.each(['approved', 'rejected'] as const)(
		'records the %s decision for an experiment revision',
		async (decision) => {
			const call = pendingCall({
				name: 'create_paper_experiment_revision',
				arguments: { draft_id: 'experiment_draft_1', draft_digest: 'a'.repeat(64) }
			});
			installApi({
				trajectory: {
					feedback: [],
					items: [
						message('msg_call_write', 'assistant', '', {
							tool_calls: [
								{
									tool_call_id: call.tool_call_id,
									name: call.name,
									arguments: call.arguments,
									position: 0
								}
							]
						})
					],
					pending_approval: call
				},
				decisionTurn: {
					status: decision === 'approved' ? 'completed' : 'rejected',
					completion_reason: decision === 'approved' ? 'model_answer' : null,
					warnings: [],
					pending_approval: null,
					error_code: null,
					messages:
						decision === 'approved'
							? [
									message('msg_result_write', 'tool', '', {
										tool_call_id: call.tool_call_id,
										tool_result: {
											...baseToolResult(call.tool_call_id),
											data: { selection_ids: ['selection_1'] },
											resource_refs: [
												{
													resource_type: 'document',
													resource_id: 'doc_1',
													href: '/workspaces/col_123/documents/doc_1'
												}
											]
										}
									}),
									message(
										'msg_final_write',
										'assistant',
										'The reviewed experiment revision was saved.'
									)
								]
							: []
				}
			});
			localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
			render(Page);

			await browserPage
				.getByRole('button', {
					name: decision === 'approved' ? 'Approve and save PaperExperiment revision' : 'Reject'
				})
				.click();

			await expect
				.element(
					browserPage.getByText(
						decision === 'approved'
							? 'The reviewed experiment revision was saved.'
							: 'The PaperExperiment revision was not saved.'
					)
				)
				.toBeInTheDocument();
			const decisionRequest = fetchMock.mock.calls.find(
				([input, init]) =>
					requestPath(input).endsWith('/decision') && requestMethod(input, init) === 'POST'
			);
			expect(requestBody(decisionRequest![0], decisionRequest![1])).toEqual({
				decision,
				arguments_digest: call.arguments_digest
			});
		}
	);

	it('presents evidence abstention without implying that a Finding will be created', async () => {
		const call = pendingCall({
			name: 'create_finding_version',
			arguments: {
				objective_id: 'obj_1',
				source_analysis_version: 2,
				statement: null,
				assertion_strength: null,
				supporting_evidence_ids: [],
				contradicting_evidence_ids: [],
				context_evidence_ids: [],
				condition_boundary_evidence_ids: [],
				limitations: ['The reported test conditions are not comparable.'],
				parent_finding_id: null,
				abstention_reason: 'no_comparable_evidence'
			}
		});
		installApi({
			messageTurn: {
				status: 'approval_required',
				completion_reason: null,
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Record that these results cannot be compared'),
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call,
				error_code: null
			}
		});

		await send('Record that these results cannot be compared');

		await expect
			.element(
				browserPage.getByText(
					'Publish this evidence abstention as a new immutable analysis version without creating a placeholder Finding.'
				)
			)
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Approve and publish evidence decision' }))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Approve and publish Finding' }))
			.not.toBeInTheDocument();
	});

	it('rejects finding feedback without implying that a review was recorded', async () => {
		const call = pendingCall({
			name: 'record_finding_feedback',
			arguments: {
				objective_id: 'obj_1',
				analysis_version: 2,
				finding_id: 'finding_1',
				review_status: 'unclear',
				issue_type: 'none'
			}
		});
		installApi({
			trajectory: {
				feedback: [],
				items: [
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call
			},
			decisionTurn: {
				status: 'rejected',
				completion_reason: null,
				warnings: [],
				messages: [],
				pending_approval: null,
				error_code: null
			}
		});
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		render(Page);

		await browserPage.getByRole('button', { name: 'Reject' }).click();

		await expect
			.element(browserPage.getByText('The research conclusion review was not recorded.'))
			.toBeInTheDocument();
	});

	it('describes starting literature analysis as an approved action without fake arguments', async () => {
		const call = pendingCall({
			name: 'start_research_process',
			arguments: {}
		});
		installApi({
			messageTurn: {
				status: 'approval_required',
				completion_reason: null,
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Start understanding these papers'),
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call,
				error_code: null
			}
		});

		await send('Start understanding these papers');

		await expect
			.element(browserPage.getByText('Literature analysis', { exact: true }))
			.toBeInTheDocument();
		await expect
			.element(
				browserPage.getByText(
					'Prepare and classify the uploaded papers, build a lightweight Paper Map, and form candidate research questions.'
				)
			)
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Approve and start' }))
			.toBeInTheDocument();
		await expect.element(browserPage.getByText('Proposed values')).not.toBeInTheDocument();
	});

	it('requires a separate approval before analyzing one research question', async () => {
		const call = pendingCall({
			name: 'start_objective_analysis',
			arguments: { objective_id: 'obj_energy_1' }
		});
		installApi({
			messageTurn: {
				status: 'approval_required',
				completion_reason: null,
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Analyze this question'),
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call,
				error_code: null
			}
		});

		await send('Analyze this question');

		await expect
			.element(browserPage.getByText('Research question evidence analysis', { exact: true }))
			.toBeInTheDocument();
		await expect
			.element(
				browserPage.getByText(
					'Inspect the selected papers, extract source-backed facts, and compare the result for this research question.'
				)
			)
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Approve and analyze' }))
			.toBeInTheDocument();
	});

	it('requires a separate approval to confirm a research question without starting analysis', async () => {
		const call = pendingCall({
			name: 'confirm_objective',
			arguments: { objective_id: 'obj_energy_1' }
		});
		installApi({
			messageTurn: {
				status: 'approval_required',
				completion_reason: null,
				warnings: [],
				messages: [
					message('msg_user_1', 'user', 'Confirm this research question'),
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call,
				error_code: null
			}
		});

		await send('Confirm this research question');

		await expect
			.element(browserPage.getByText('Research question confirmation', { exact: true }))
			.toBeInTheDocument();
		await expect
			.element(
				browserPage.getByText('How does laser energy affect Ti-6Al-4V strength?', { exact: true })
			)
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByText('obj_energy_1', { exact: true }))
			.not.toBeInTheDocument();
		await expect
			.element(
				browserPage.getByText(
					'Confirm this reviewed research question without starting its analysis.'
				)
			)
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Approve confirmation' }))
			.toBeInTheDocument();
	});

	it('records a rejected literature-analysis start without implying that work ran', async () => {
		const call = pendingCall({
			name: 'start_research_process',
			arguments: {}
		});
		installApi({
			trajectory: {
				feedback: [],
				items: [
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call
			},
			decisionTurn: {
				status: 'rejected',
				completion_reason: null,
				warnings: [],
				messages: [],
				pending_approval: null,
				error_code: null
			}
		});
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		render(Page);

		await browserPage.getByRole('button', { name: 'Reject' }).click();

		await expect
			.element(browserPage.getByText('Literature analysis was not started.'))
			.toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('link', { name: 'Open literature analysis' }))
			.not.toBeInTheDocument();
	});

	it('records an exact rejection and creates no objective resource', async () => {
		const call = pendingCall();
		installApi({
			trajectory: {
				feedback: [],
				items: [
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call
			},
			decisionTurn: {
				status: 'rejected',
				completion_reason: null,
				warnings: [],
				messages: [],
				pending_approval: null,
				error_code: null
			}
		});
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		render(Page);

		await browserPage.getByRole('button', { name: 'Reject' }).click();

		await expect
			.element(
				browserPage.getByText('The proposed write was rejected. No research objective was created.')
			)
			.toBeInTheDocument();
		const decisionRequest = fetchMock.mock.calls.find(
			([input, init]) =>
				requestPath(input as string | URL | Request).endsWith('/decision') &&
				requestMethod(input as string | URL | Request, init as RequestInit) === 'POST'
		);
		expect(requestBody(decisionRequest![0], decisionRequest![1])).toEqual({
			decision: 'rejected',
			arguments_digest: 'digest_exact_1'
		});
		await expect
			.element(browserPage.getByRole('link', { name: 'Open research objective' }))
			.not.toBeInTheDocument();
	});

	it('executes an approved write and links the canonical objective', async () => {
		const call = pendingCall();
		installApi({
			trajectory: {
				feedback: [],
				items: [
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call
			},
			decisionTurn: {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					message('msg_result_write', 'tool', '', {
						tool_call_id: call.tool_call_id,
						tool_result: {
							tool_call_id: call.tool_call_id,
							status: 'succeeded',
							data: { objective_id: 'obj_new_1' },
							resource_refs: [
								{
									resource_type: 'research_objective',
									resource_id: 'obj_new_1',
									href: '/workspaces/col_123/objectives/obj_new_1'
								}
							],
							warnings: [],
							error_code: null,
							error_message: null
						}
					}),
					message(
						'msg_final_write',
						'assistant',
						'The objective candidate was created for your review.'
					)
				],
				pending_approval: null,
				error_code: null
			}
		});
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		render(Page);

		await browserPage.getByRole('button', { name: 'Approve and create' }).click();

		const objectiveLink = browserPage.getByRole('link', { name: 'Open research objective' });
		await expect
			.element(objectiveLink)
			.toHaveAttribute('href', '/workspaces/col_123/objectives/obj_new_1');
		await expect
			.element(browserPage.getByText('The objective candidate was created for your review.'))
			.toBeInTheDocument();
		const decisionRequest = fetchMock.mock.calls.find(
			([input, init]) =>
				requestPath(input as string | URL | Request).endsWith('/decision') &&
				requestMethod(input as string | URL | Request, init as RequestInit) === 'POST'
		);
		expect(requestBody(decisionRequest![0], decisionRequest![1])).toEqual({
			decision: 'approved',
			arguments_digest: 'digest_exact_1'
		});
	});

	it('restores a persisted pending approval after refresh', async () => {
		const call = pendingCall();
		localStorage.setItem('lens.chatSession.researcher_1:col_123', session.conversation_id);
		installApi({
			trajectory: {
				feedback: [],
				items: [
					message('msg_call_write', 'assistant', '', {
						tool_call_id: null,
						tool_calls: [
							{
								tool_call_id: call.tool_call_id,
								name: call.name,
								arguments: call.arguments,
								position: 0
							}
						]
					})
				],
				pending_approval: call
			}
		});

		render(Page);

		await expect
			.element(browserPage.getByRole('heading', { name: 'Approval required' }))
			.toBeInTheDocument();
		await expect.element(browserPage.getByLabelText('Message', { exact: true })).toBeDisabled();
		expect(
			fetchMock.mock.calls.some(
				([input, init]) =>
					requestPath(input as string | URL | Request).endsWith('/messages') &&
					requestMethod(input as string | URL | Request, init as RequestInit) === 'GET'
			)
		).toBe(true);
	});

	it('discards stale Goal storage and starts Chat without a compatibility request', async () => {
		localStorage.setItem('lens.goalSession.col_123', 'goal_legacy_1');
		localStorage.setItem('lens.goalSessionHistory.col_123', '[{"conversation_id":"goal_legacy_1"}]');
		installApi();
		fetchMock.mockImplementationOnce(() =>
			Promise.resolve(
				new Response(
					JSON.stringify({ user_id: session.user_id, email: 'researcher@example.test' }),
					{ headers: { 'Content-Type': 'application/json' } }
				)
			)
		);
		await fetchCurrentSession();

		await renderReady();

		expect(localStorage.getItem('lens.goalSession.col_123')).toBeNull();
		expect(localStorage.getItem('lens.goalSessionHistory.col_123')).toBeNull();
		expect(
			fetchMock.mock.calls.some(([input]) =>
				requestPath(input as string | URL | Request).includes('/goal-sessions')
			)
		).toBe(false);
		expect(
			fetchMock.mock.calls.some(
				([input, init]) =>
					requestPath(input as string | URL | Request) === '/api/v1/conversations' &&
					requestMethod(input as string | URL | Request, init as RequestInit) === 'POST'
			)
		).toBe(true);
	});
});
