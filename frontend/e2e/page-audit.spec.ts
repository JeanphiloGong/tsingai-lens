import { mkdirSync } from 'node:fs';
import { join } from 'node:path';

import { expect, test, type Page, type Route } from '@playwright/test';
import type { ChatFeedbackInput, ChatMessageFeedback } from '../src/lib/conversation/api';

const workspaceId = 'col_123';
const documentId = 'doc_1';
const objectiveId = 'obj_1';
const sessionId = 'chat_1';
const screenshotDir = process.env.PAGE_AUDIT_SCREENSHOT_DIR ?? '';

type TaskFixtureTurn = {
	messages?: Array<Record<string, unknown>>;
	status?: string;
	pending_approval?: Record<string, unknown> | null;
	transcript?: Array<Record<string, unknown>>;
	checkpoint_revision?: number;
	error_code?: string | null;
	content?: string;
	message_id?: string | null;
	progress?: Record<string, unknown>;
};

const taskFixtures = new Map<
	string,
	{ triggerMessageId: string; turn: TaskFixtureTurn; finalMessageId: string | null }
>();
const taskOwners = new Map<string, string>();
const latestTaskByConversation = new Map<string, string>();
let taskSequence = 0;

if (screenshotDir) {
	mkdirSync(screenshotDir, { recursive: true });
}

const routes = [
	['/', 'Lens Workbench'],
	['/docs', 'Using Lens'],
	['/system', 'System'],
	[`/workspaces/${workspaceId}`, 'Research questions are ready to review'],
	[`/workspaces/${workspaceId}/documents`, 'Papers'],
	[`/workspaces/${workspaceId}/documents/${documentId}?view=parsed-paper`, 'Paper A'],
	[`/workspaces/${workspaceId}/objectives`, 'Research objectives'],
	[
		`/workspaces/${workspaceId}/objectives/${objectiveId}`,
		'How does heat treatment affect LPBF 316L tensile strength?'
	],
	[`/workspaces/${workspaceId}/assistant`, 'Conversation']
] as const;

test.describe('page interaction audit', () => {
	test.beforeEach(async ({ page }) => {
		taskFixtures.clear();
		taskOwners.clear();
		latestTaskByConversation.clear();
		taskSequence = 0;
		await page.emulateMedia({ reducedMotion: 'reduce' });
		await mockApis(page);
	});

	for (const width of [390, 1440]) {
		test(`groups paper source failures without optional metadata warnings at ${width}px`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height: 950 });
			const errors: string[] = [];
			page.on('pageerror', (error) => errors.push(error.message));
			await page.addInitScript(() => {
				localStorage.setItem('retrieval.lang', 'en');
				localStorage.setItem('lens.chatSession.user_1:col_123', 'chat_1');
			});
			const papers = [
				{
					document_id: 'doc_1',
					filename: 'P002-preheating.pdf',
					source_status: 'available',
					map_status: 'not_available',
					abstract_status: 'not_found'
				},
				{
					document_id: 'doc_read_failed',
					filename: 'Heat treatment of additively manufactured stainless steel.pdf',
					source_status: 'read_failed'
				},
				{
					document_id: 'doc_preparing',
					filename: 'Tensile test conditions.pdf',
					source_status: 'preparing'
				}
			];
			await page.route('**/api/v1/conversations?*', (route) =>
				route.fulfill(json({ items: [chatSession()], limit: 12, offset: 0 }))
			);
			await page.route(`**/api/v1/conversations/${sessionId}/messages`, (route) =>
				route.fulfill(
					json({
						items: [
							agentMessage(
								'browse-question',
								'user',
								'Find the preheating paper and inspect its experimental conditions.'
							),
							agentMessage('browse-call', 'assistant', '', {
								tool_calls: [
									{
										tool_call_id: 'browse-papers',
										name: 'browse_workspace_papers',
										arguments: {},
										position: 0
									}
								]
							}),
							agentMessage('browse-result', 'tool', '', {
								tool_call_id: 'browse-papers',
								tool_result: {
									tool_call_id: 'browse-papers',
									status: 'succeeded',
									error_code: null,
									error_message: null,
									data: { papers, returned_paper_count: 3, paper_total: 100, next_offset: 3 },
									warnings: ['Prepared Source content is unavailable for 1 paper(s) on this page.'],
									resource_refs: papers.map((paper) => ({
										resource_type: 'document',
										resource_id: paper.document_id,
										href: `/workspaces/${workspaceId}/documents/${paper.document_id}`
									}))
								}
							}),
							agentMessage(
								'browse-answer',
								'assistant',
								'The preheating paper is available for inspection. One other paper cannot currently be read and another is still being prepared.'
							)
						],
						pending_approval: null,
						feedback: [],
						running: false
					})
				)
			);
			registerTaskFixture('task_paper_browse', 'browse-question', {
				messages: [
					agentMessage(
						'browse-question',
						'user',
						'Find the preheating paper and inspect its experimental conditions.'
					),
					agentMessage(
						'browse-answer',
						'assistant',
						'The preheating paper is available for inspection. One other paper cannot currently be read and another is still being prepared.'
					)
				],
				status: 'completed',
				checkpoint_revision: 2,
				transcript: [
					{
						entry_id: 'browse-use',
						task_id: 'task_paper_browse',
						sequence: 1,
						checkpoint_revision: 1,
						kind: 'tool_use',
						operation_id: 'op-browse',
						tool_call_id: 'call-browse',
						tool_name: 'browse_workspace_papers'
					},
					{
						entry_id: 'browse-result',
						task_id: 'task_paper_browse',
						sequence: 2,
						checkpoint_revision: 2,
						kind: 'tool_result',
						operation_id: 'op-browse',
						tool_call_id: 'call-browse',
						tool_name: 'browse_workspace_papers',
						summary: '3 papers listed on this page; 97 remain on later pages',
						safe_output: '3 papers listed on this page; 97 remain on later pages',
						artifacts: papers.map((paper) => ({
							artifact_id: `paper-${paper.document_id}`,
							kind: 'source',
							title: paper.filename,
							href: `/workspaces/${workspaceId}/documents/${paper.document_id}`
						}))
					}
				]
			});
			await page.route(`**/api/v1/conversations/${sessionId}/messages`, (route) =>
				route.fulfill(
					json({
						conversation: { ...chatSession(), current_task_id: 'task_paper_browse' },
						items: taskFixtures.get('task_paper_browse')!.turn.messages,
						feedback: [],
						active_tasks: []
					})
				)
			);
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			const activity = page.getByTestId('task-transcript-task_paper_browse');
			await expect(activity).toBeVisible();
			await expect(activity).toContainText('Browse workspace papers');
			await activity.locator('button.fold').click({ force: true });
			await activity.locator('.steps details > summary').click({ force: true });
			await expect(activity.getByRole('link', { name: 'P002-preheating.pdf' })).toHaveAttribute(
				'href',
				`/workspaces/${workspaceId}/documents/doc_1?return_to=%2Fworkspaces%2F${workspaceId}%2Fassistant`
			);
			await expect(
				activity.getByRole('link', {
					name: 'Heat treatment of additively manufactured stainless steel.pdf'
				})
			).toHaveAttribute(
				'href',
				`/workspaces/${workspaceId}/documents/doc_read_failed?return_to=%2Fworkspaces%2F${workspaceId}%2Fassistant`
			);
			await expectNoHorizontalOverflow(page);
			if (screenshotDir)
				await page.screenshot({
					path: join(screenshotDir, `paper-source-failures-${width}.png`),
					fullPage: true
				});
			expect(errors).toEqual([]);
		});
	}

	for (const width of [390, 1440]) {
		test(`resumes partial response text on the same message at ${width}px`, async ({ page }) => {
			await page.setViewportSize({ width, height: 950 });
			const errors: string[] = [];
			page.on('pageerror', (error) => errors.push(error.message));
			await page.addInitScript(() =>
				localStorage.setItem('lens.chatSession.user_1:col_123', 'chat_1')
			);
			const first = 'Match test temperature, ';
			const second = first + 'specimen orientation, and heat treatment.\n\n$\\sigma = F/A$';
			const started = new Date().toISOString();
			let stage = 0;
			let writes = 0;
			let eventCalls = 0;
			registerTaskFixture('task_partial', 'question_1', {
				messages: [
					agentMessage('question_1', 'user', 'Explain matched LPBF tensile conditions', {
						created_at: started
					})
				],
				status: 'running',
				checkpoint_revision: 1
			});
			await page.route('**/api/v1/conversations/chat_1/messages', (route) => {
				if (route.request().method() === 'POST') writes++;
				const fixture = taskFixtures.get('task_partial')!;
				if (stage === 2) {
					fixture.turn = {
						...fixture.turn,
						status: 'completed',
						messages: [
							agentMessage('question_1', 'user', 'Explain matched LPBF tensile conditions', {
								created_at: started
							}),
							agentMessage('answer_1', 'assistant', second, { created_at: started })
						]
					};
					fixture.finalMessageId = 'answer_1';
				}
				return route.fulfill(
					json({
						conversation: { ...chatSession(), current_task_id: 'task_partial' },
						items: fixture.turn.messages,
						feedback: [],
						active_tasks:
							stage === 2
								? []
								: [
										{
											task_id: 'task_partial',
											status: 'running',
											checkpoint_revision: 1,
											active_operation: null
										}
									]
					})
				);
			});
			await page.route('**/api/v1/conversations/chat_1/tasks/task_partial/events?*', (route) => {
				eventCalls++;
				return route.fulfill(
					eventCalls === 1
						? json({ detail: 'Task event stream unavailable' }, 503)
						: {
								contentType: 'text/event-stream',
								body: `event: message.delta\ndata: ${JSON.stringify({ task_id: 'task_partial', message_id: 'answer_1', text: second })}\n\nevent: task.snapshot\ndata: ${JSON.stringify({ task_id: 'task_partial', status: 'completed', checkpoint_revision: 2 })}\n\n`
							}
				);
			});
			try {
				await page.goto(`/workspaces/${workspaceId}/assistant`);
				await expect(page.getByTestId('research-recovery')).toBeVisible();
				stage = 2;
				await page.getByRole('button', { name: 'Check result', exact: true }).click();
				await expect(page.getByTestId('assistant-message').last()).toContainText(
					'Match test temperature, specimen orientation, and heat treatment.'
				);
				await expect(page.getByTestId('assistant-message').last().locator('math')).toHaveCount(1);
				await expect(page.getByTestId('research-progress')).toHaveCount(0);
				await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
				expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
					true
				);
				if (screenshotDir)
					await page.screenshot({ path: join(screenshotDir, `response-resumed-${width}.png`) });
				expect(eventCalls).toBeGreaterThan(0);
				expect(writes).toBe(0);
				expect(errors).toEqual([]);
			} finally {
				stage = 2;
			}
		});
	}

	for (const width of [390, 1440]) {
		test(`restores running research beside its answer and in history at ${width}px`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height: 950 });
			const errors: string[] = [];
			page.on('pageerror', (error) => errors.push(error.message));
			let running = true;
			let checkpoint = false;
			let toolResults = false;
			let unavailable = false;
			let taskEventCalls = 0;
			const taskId = 'task_work';
			const started = new Date(Date.now() - 65000).toISOString();
			const question = 'Compare heat treatment conditions';
			const requests: string[] = [];
			await page.addInitScript(
				({ question, started }) => {
					if (localStorage.getItem('lens.chatSession.user_1:col_123')) return;
					localStorage.setItem('lens.chatSession.user_1:col_123', 'chat_done');
					localStorage.setItem(
						'lens.chatSessionHistory.user_1:col_123',
						JSON.stringify([
							{
								conversation_id: 'chat_work',
								title: question,
								created_at: started,
								updated_at: started
							},
							{
								conversation_id: 'chat_done',
								title: 'Earlier comparison',
								created_at: started,
								updated_at: started
							}
						])
					);
				},
				{ question, started }
			);
			registerTaskFixture(
				taskId,
				'work-q',
				{
					messages: [
						agentMessage('work-q', 'user', question, {
							conversation_id: 'chat_work',
							created_at: started
						})
					],
					status: 'running',
					checkpoint_revision: 1,
					transcript: []
				},
				'chat_work'
			);
			await page.route('**/api/v1/conversations/*{,/messages}', (route) => {
				const path = new URL(route.request().url()).pathname;
				const id = path.split('/')[4];
				requests.push(route.request().method());
				if (id === 'chat_done' && path.endsWith('/messages'))
					return route.fulfill(
						json({
							conversation: { ...chatSession(), conversation_id: id },
							items: [
								agentMessage('done-q', 'user', 'Earlier comparison'),
								agentMessage('done-a', 'assistant', 'Earlier comparison completed')
							],
							feedback: [],
							active_tasks: []
						})
					);
				if (!path.endsWith('/messages'))
					return route.fulfill(
						json({
							...chatSession(),
							conversation_id: id,
							current_task_id: id === 'chat_work' ? taskId : null
						})
					);
				if (unavailable)
					return route.fulfill(json({ detail: 'Progress temporarily unavailable' }, 503));
				const fixture = taskFixtures.get(taskId)!;
				if (!checkpoint)
					return route.fulfill(
						json({
							conversation: { ...chatSession(), conversation_id: id, current_task_id: taskId },
							items: fixture.turn.messages,
							feedback: [],
							active_tasks: [
								{
									task_id: taskId,
									status: 'running',
									checkpoint_revision: 1,
									active_operation: null
								}
							]
						})
					);
				if (toolResults) {
					fixture.turn.transcript = [
						{
							entry_id: 'read-a-use',
							task_id: taskId,
							sequence: 1,
							checkpoint_revision: 2,
							kind: 'tool_use',
							operation_id: 'op-a',
							tool_call_id: 'read-a',
							tool_name: 'read_source'
						},
						{
							entry_id: 'read-a-result',
							task_id: taskId,
							sequence: 2,
							checkpoint_revision: 2,
							kind: 'tool_result',
							operation_id: 'op-a',
							tool_call_id: 'read-a',
							tool_name: 'read_source',
							summary: 'Read Source A'
						}
					];
				}
				if (!running) {
					fixture.turn.status = 'completed';
					fixture.turn.messages = [
						agentMessage('work-q', 'user', question, { conversation_id: id, created_at: started }),
						agentMessage(
							'work-a',
							'assistant',
							'The reported heat treatments differ; compare matched tensile conditions.',
							{ conversation_id: id }
						)
					];
					fixture.finalMessageId = 'work-a';
				}
				return route.fulfill(
					json({
						conversation: { ...chatSession(), conversation_id: id, current_task_id: taskId },
						items: fixture.turn.messages,
						feedback: [],
						active_tasks: running
							? [
									{
										task_id: taskId,
										status: 'running',
										checkpoint_revision: fixture.turn.checkpoint_revision ?? 1,
										active_operation: null
									}
								]
							: []
					})
				);
			});
			await page.route('**/api/v1/conversations/chat_work/tasks/task_work', (route) => {
				const fixture = taskFixtures.get(taskId)!;
				return route.fulfill(json(taskDetailPayload(taskId, fixture)));
			});
			await page.route('**/api/v1/conversations/chat_work/tasks/task_work/transcript', (route) =>
				route.fulfill(json(taskTranscriptPayload(taskId, taskFixtures.get(taskId))))
			);
			await page.route('**/api/v1/conversations/chat_work/tasks/task_work/events?*', (route) => {
				taskEventCalls += 1;
				if (taskEventCalls === 1 || unavailable)
					return route.fulfill(json({ detail: 'Progress temporarily unavailable' }, 503));
				return route.fulfill({
					contentType: 'text/event-stream',
					body: 'event: task.snapshot\\ndata: {"task_id":"task_work","status":"running","checkpoint_revision":1}\\n\\n'
				});
			});

			await page.route('**/api/v1/conversations?*', (route) =>
				route.fulfill(
					json({
						items: [
							{
								...chatSession(),
								conversation_id: 'chat_work',
								title: question,
								status: running ? 'running' : 'idle'
							},
							{
								...chatSession(),
								conversation_id: 'chat_done',
								title: 'Earlier comparison',
								status: 'idle'
							}
						],
						limit: 12,
						offset: 0
					})
				)
			);
			const history = () => page.locator('.history-select').filter({ hasText: question });
			const openHistory = async () => {
				if (width < 820)
					await page.getByRole('button', { name: 'Show history', exact: true }).click();
			};
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			await expect(page.getByTestId('assistant-message')).toContainText(
				'Earlier comparison completed'
			);
			await openHistory();
			await expect(history()).toContainText('Working');
			if (screenshotDir)
				await page.screenshot({ path: join(screenshotDir, `research-history-${width}.png`) });
			await history().click();
			const progress = page.getByTestId('research-progress');
			await expect(progress).toBeVisible();
			await expect(page.locator('.assistant-message').filter({ has: progress })).toHaveCount(1);
			await expect(progress).toContainText('Working');
			await expect(page.locator('.welcome-state')).toHaveCount(0);
			await expect(progress.locator('.progress-meta')).toContainText('0s');
			checkpoint = true;
			await page.getByRole('button', { name: 'Check result', exact: true }).click();
			await expect(page.getByTestId('user-message')).toContainText(question);
			await expect(progress.locator('.progress-meta')).toContainText('0s');
			await page.locator('.back-workspace').click();
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			await expect(progress).toBeVisible();
			toolResults = true;
			await expect(page.getByTestId('task-transcript-task_work')).toBeVisible();
			await page.reload();
			await expect(page.getByTestId('task-transcript-task_work')).toBeInViewport();
			await expect(progress).toHaveCount(0);
			expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
				true
			);
			if (screenshotDir)
				await page.screenshot({ path: join(screenshotDir, `research-reentry-${width}.png`) });
			unavailable = true;
			await page.getByRole('button', { name: 'Check result', exact: true }).click();
			await expect(page.locator('[data-testid="research-recovery"][role="alert"]')).toBeVisible();
			await expect(page.getByTestId('task-transcript-task_work')).toBeVisible();
			unavailable = false;
			await page.getByRole('button', { name: 'Check result', exact: true }).click();
			await expect(page.locator('[data-testid="research-recovery"][role="alert"]')).toHaveCount(0);
			await openHistory();
			await page.locator('.history-select').filter({ hasText: 'Earlier comparison' }).click();
			await expect(page.getByTestId('assistant-message')).toContainText(
				'Earlier comparison completed'
			);
			await openHistory();
			await expect(history()).toContainText('Working');
			running = false;
			await expect(history()).not.toContainText('Working', { timeout: 10000 });
			await history().click();
			await expect(page.getByTestId('assistant-message').last()).toContainText(
				'The reported heat treatments differ'
			);
			await expect(progress).toHaveCount(0);
			expect(requests.every((method) => method === 'GET')).toBe(true);
			expect(errors).toEqual([]);
		});
	}

	for (const width of [390, 1440]) {
		test(`keeps document and standalone conversations separate at ${width}px`, async ({ page }) => {
			await page.setViewportSize({ width, height: 900 });
			const errors: string[] = [];
			page.on('pageerror', (error) => errors.push(error.message));
			const turns = new Map<string, ReturnType<typeof agentMessage>[]>();
			const submissions: string[] = [];
			let created = 0;
			await page.route(
				(url) => url.pathname === '/api/v1/conversations',
				(route) => {
					if (route.request().method() === 'GET')
						return route.fulfill(
							json({
								items: [...turns.keys()].map((id) => ({
									...chatSession(),
									conversation_id: id,
									title: turns.get(id)?.find((message) => message.role === 'user')?.content ?? id
								})),
								limit: 12,
								offset: 0
							})
						);
					const id = `scope_${++created}`;
					turns.set(id, []);
					return route.fulfill(json({ ...chatSession(), conversation_id: id }, 201));
				}
			);
			await page.route('**/api/v1/conversations/*{,/messages}', (route) => {
				const path = new URL(route.request().url()).pathname;
				const parts = path.split('/');
				const id = parts[4];
				const taskMatch = path.match(
					/^\/api\/v1\/conversations\/([^/]+)\/tasks\/([^/]+)(?:\/(events|transcript))?$/
				);
				if (taskMatch) {
					const fixture = taskFixtures.get(taskMatch[2]);
					if (taskMatch[3] === 'events') {
						const detail = taskDetailPayload(taskMatch[2], fixture);
						return route.fulfill({
							contentType: 'text/event-stream',
							body: `event: task.snapshot\\ndata: ${JSON.stringify({ task_id: taskMatch[2], status: detail.status, checkpoint_revision: detail.checkpoint_revision })}\\n\\n`
						});
					}
					if (taskMatch[3] === 'transcript')
						return route.fulfill(json(taskTranscriptPayload(taskMatch[2], fixture)));
					return route.fulfill(json(taskDetailPayload(taskMatch[2], fixture)));
				}
				const taskList = path.match(/^\/api\/v1\/conversations\/([^/]+)\/tasks$/);
				if (taskList)
					return route.fulfill(
						json({
							items: [...taskFixtures.entries()]
								.filter(([taskId]) => taskOwners.get(taskId) === taskList[1])
								.map(([taskId, fixture]) => taskDetailPayload(taskId, fixture)),
							limit: 100,
							offset: 0
						})
					);
				if (!turns.has(id)) return route.fulfill(json({ detail: 'Session not found' }, 404));
				if (parts.at(-1) !== 'messages')
					return route.fulfill(
						json({
							...chatSession(),
							conversation_id: id,
							current_task_id: latestTaskByConversation.get(id) ?? null
						})
					);
				if (route.request().method() === 'GET')
					return route.fulfill(
						json({
							conversation: {
								...chatSession(),
								conversation_id: id,
								current_task_id: latestTaskByConversation.get(id) ?? null
							},
							items: turns.get(id),
							feedback: [],
							pending_approval: null,
							active_tasks: []
						})
					);
				const body = route.request().postDataJSON();
				submissions.push(id);
				const messages = [
					agentMessage(`${id}-user-${submissions.length}`, 'user', body.message, {
						conversation_id: id,
						source_contexts: body.source_contexts ?? []
					}),
					agentMessage(
						`${id}-answer-${submissions.length}`,
						'assistant',
						`Answer for ${id}. [Read paper](/workspaces/${workspaceId}/documents/${documentId}).`,
						{ conversation_id: id }
					)
				];
				turns.set(id, [...turns.get(id)!, ...messages]);
				return route.fulfill(sseTurn({ messages }));
			});
			const openReaderChat = async () => {
				await page
					.locator('.reader-header')
					.getByRole('button', { name: 'Ask research assistant', exact: true })
					.click();
				await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
			};
			const answers = page.getByTestId('assistant-message');
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			await sendAgentMessage(page, 'Compare the heat treatments');
			await expect(answers).toContainText('Answer for scope_1');
			await answers.getByRole('link', { name: 'Read paper' }).click();
			await openReaderChat();
			expect(created).toBe(2);
			await expect(answers).toHaveCount(0);
			await sendAgentMessage(page, 'Inspect the specimen preparation');
			await expect(answers).toContainText('Answer for scope_2');
			await page.getByRole('button', { name: 'Back to papers', exact: true }).click();
			await openReaderChat();
			await expect(answers).toContainText('Answer for scope_2');
			expect(created).toBe(2);

			await page.goto(`/workspaces/${workspaceId}/assistant`);
			await expect(answers).toContainText('Answer for scope_1');
			await page.getByRole('button', { name: 'New session', exact: true }).click();
			await expect(answers).toHaveCount(0);
			await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
			expect(created).toBe(3);
			await page.goto(`/workspaces/${workspaceId}/documents/${documentId}`);
			await openReaderChat();
			await expect(answers).toContainText('Answer for scope_2');
			await page.reload();
			await openReaderChat();
			await expect(answers).toContainText('Answer for scope_2');
			expect(created).toBe(3);
			const other = await page.context().newPage();
			await mockApis(other);
			await other.route(
				(url) => url.pathname === '/api/v1/conversations',
				(route) => {
					if (route.request().method() === 'GET')
						return route.fulfill(
							json({
								items: [...turns.keys()].map((id) => ({
									...chatSession(),
									conversation_id: id,
									title: turns.get(id)?.find((message) => message.role === 'user')?.content ?? id
								})),
								limit: 12,
								offset: 0
							})
						);
					const id = `scope_${++created}`;
					turns.set(id, []);
					return route.fulfill(json({ ...chatSession(), conversation_id: id }, 201));
				}
			);
			await other.route('**/api/v1/conversations/*{,/messages}', (route) => {
				const path = new URL(route.request().url()).pathname;
				return route.fulfill(
					json(
						path.endsWith('/messages')
							? { items: [], feedback: [], pending_approval: null }
							: { ...chatSession(), conversation_id: path.split('/')[4] }
					)
				);
			});
			await other.goto(`/workspaces/${workspaceId}/assistant`);
			await expect(other.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
			await other.getByRole('button', { name: 'New session', exact: true }).click();
			await expect.poll(() => created).toBe(4);
			await expect(other.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
			expect(created).toBe(4);
			await other.close();
			await sendAgentMessage(page, 'Check the test temperature too');
			await expect(answers).toHaveCount(2);
			await page
				.locator('.embedded-toolbar')
				.getByRole('button', { name: 'Conversation history' })
				.click();
			await expect(page.locator('.embedded-history-select')).toHaveCount(4);
			await page
				.locator('.embedded-history')
				.getByRole('button', { name: 'Compare the heat treatments' })
				.click();
			await expect(answers).toContainText('Answer for scope_1');
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
			await expect(answers).toHaveCount(0);
			if (width < 820) await page.getByRole('button', { name: 'Show history' }).click();
			await page
				.locator('.history-select')
				.filter({ hasText: 'Inspect the specimen preparation' })
				.click();
			await expect(answers).toHaveCount(2);
			await expect(answers.first()).toContainText('Answer for scope_2');
			expect(submissions).toEqual(['scope_1', 'scope_2', 'scope_2']);
			expect(turns.get('scope_1')).toHaveLength(2);
			expect(turns.get('scope_2')).toHaveLength(4);
			expect(errors).toEqual([]);
			if (screenshotDir)
				await page.screenshot({ path: join(screenshotDir, `session-scope-${width}.png`) });
		});
	}

	for (const width of [320, 1024, 1440]) {
		test(`compares paper tabs with independent reading and shared conversation at ${width}px`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height: 1000 });
			const errors: string[] = [];
			page.on('pageerror', (error) => errors.push(error.message));
			const papers = [
				{
					id: 'doc_1',
					title: 'LPBF 316L study A',
					filename: 'paper-a.pdf',
					methods:
						'Specimens were solution treated at 1040 C for 30 minutes and tensile tested at 293 K.'
				},
				{
					id: 'doc_2',
					title: 'LPBF 316L study B',
					filename: 'paper-b.pdf',
					methods:
						'Specimens were stress relieved at 650 C for 2 hours and tensile tested at 293 K.'
				}
			];
			const reads: string[] = [];
			let failSecondPaper = true;
			await page.route(
				new RegExp(`/api/v1/workspaces/${workspaceId}/documents/profiles(?:\\?.*)?$`),
				(route) =>
					route.fulfill(
						json({
							...documentProfiles(),
							items: papers.map((paper) => ({
								...documentProfile(),
								document_id: paper.id,
								description: paper.title
							})),
							count: 2,
							total: 2
						})
					)
			);

			await page.route(`**/api/v1/workspaces/${workspaceId}/documents/*/*`, (route) => {
				const parts = new URL(route.request().url()).pathname.split('/');
				const paper = papers.find((item) => item.id === parts.at(-2));
				if (!paper) return route.fallback();
				const kind = parts.at(-1);
				if (kind !== 'content' && kind !== 'markdown') return route.fallback();
				reads.push(`${paper.id}:${kind}`);
				if (paper.id === 'doc_2' && failSecondPaper)
					return route.fulfill(json({ detail: 'Source temporarily unavailable' }, 503));
				const blocks = [
					{
						block_id: 'methods',
						block_type: 'paragraph',
						heading_path: 'Methods',
						order: 0,
						text: paper.methods,
						page: 2,
						text_unit_ids: []
					},
					...Array.from({ length: 20 }, (_, index) => ({
						block_id: `results-${index}`,
						block_type: 'paragraph',
						heading_path: `Results ${index + 1}`,
						order: index + 1,
						text: `Measurement ${index + 1}: compare the specimen state, processing history and test conditions before interpreting the reported tensile response.`,
						page: index + 3,
						text_unit_ids: []
					}))
				];
				return route.fulfill(
					json(
						kind === 'content'
							? {
									...documentContent(),
									document_id: paper.id,
									title: paper.title,
									source_filename: paper.filename,
									blocks
								}
							: {
									...documentMarkdown(),
									document_id: paper.id,
									title: paper.title,
									source_filename: paper.filename,
									markdown:
										`# ${paper.title}\n\n` +
										blocks.map((block) => `## ${block.heading_path}\n\n${block.text}`).join('\n\n'),
									source_map: blocks.map((block) => ({
										...documentMarkdown().source_map[0],
										markdown_anchor: `block-${block.block_id}`,
										artifact_id: block.block_id,
										block_id: block.block_id,
										heading_path: block.heading_path,
										page: block.page
									}))
								}
					)
				);
			});
			let sessionsCreated = 0;
			let submitted: {
				source_contexts: { document_id: string; source_ref: string }[];
				message: string;
			} | null = null;
			await page.route('**/api/v1/conversations', (route) => {
				sessionsCreated += 1;
				return route.fulfill(json(chatSession(), 201));
			});
			await page.route(`**/api/v1/conversations/${sessionId}/messages`, (route) => {
				if (route.request().method() === 'GET') {
					const taskId = latestTaskByConversation.get(sessionId) ?? null;
					const fixture = taskId ? taskFixtures.get(taskId) : undefined;
					return route.fulfill(
						json({
							conversation: { ...chatSession(), current_task_id: taskId },
							items: fixture?.turn.messages ?? [],
							feedback: [],
							pending_approval: null,
							active_tasks: []
						})
					);
				}
				submitted = route.request().postDataJSON();
				return route.fulfill(
					sseTurn({
						messages: [
							agentMessage('compare-user', 'user', submitted!.message, {
								source_contexts: submitted!.source_contexts
							}),
							agentMessage(
								'compare-answer',
								'assistant',
								'The [methods in study A](/workspaces/col_123/documents/doc_1?source_ref=methods) and [methods in study B](/workspaces/col_123/documents/doc_2?source_ref=methods) use different heat treatments. The tensile test temperature matches, but the material states are not equivalent.'
							)
						],
						status: 'completed',
						completion_reason: 'model_answer',
						pending_approval: null,
						error_code: null,
						warnings: []
					} as Parameters<typeof sseTurn>[0])
				);
			});
			await page.goto(`/workspaces/${workspaceId}/documents`);
			await page.locator('.paper-row').filter({ hasText: papers[0].title }).click();
			const paneA = page.locator('.reader-pane[data-document-id="doc_1"]');
			const paneB = page.locator('.reader-pane[data-document-id="doc_2"]');
			await expect(paneA.getByTestId('markdown-paper-reader')).toBeVisible();
			await paneA.getByTestId('markdown-paper-reader').evaluate((node) => {
				node.scrollTop = 640;
			});
			const scrollA = await paneA
				.getByTestId('markdown-paper-reader')
				.evaluate((node) => node.scrollTop);
			expect(scrollA).toBeGreaterThan(500);
			await page.locator('.library-link').click();
			await expect(page.locator('.document-workspace.expanded')).toHaveCount(0);
			await page.locator('.paper-row').filter({ hasText: papers[1].title }).click();
			const tabs = page.getByRole('tablist', { name: 'Open papers' });
			await expect(tabs.getByRole('tab')).toHaveCount(2);
			await expect(paneB.getByRole('alert')).toBeVisible();
			failSecondPaper = false;
			await paneB.getByRole('button', { name: 'Retry loading paper' }).click();
			await expect(paneB.getByTestId('markdown-paper-reader')).toBeVisible();
			await tabs.getByRole('tab', { name: papers[0].title }).focus();
			await tabs.getByRole('tab', { name: papers[0].title }).press('Enter');
			expect(
				await paneA.getByTestId('markdown-paper-reader').evaluate((node) => node.scrollTop)
			).toBe(scrollA);
			await paneA.locator('[data-source-ref="methods"]').click();
			await tabs.getByRole('tab', { name: papers[1].title }).focus();
			await tabs.getByRole('tab', { name: papers[1].title }).press('Enter');
			await paneB.locator('[data-source-ref="methods"]').click();
			await page.getByRole('button', { name: 'Review selected passages', exact: true }).click();
			await expect(page.locator('.selection-tray li')).toHaveCount(2);
			await page.locator('.selection-tray li').first().getByRole('link').click();
			await expect(paneA.getByTestId('markdown-active-source')).toContainText(papers[0].methods);
			if (width >= 1100) {
				await page.getByRole('button', { name: 'Compare two papers', exact: true }).click();
				await expect(paneA).toBeVisible();
				await expect(paneB).toBeVisible();
				const divider = page.getByRole('separator', { name: 'Resize paper panes' });
				await divider.focus();
				await divider.press('ArrowRight');
				await expect(divider).toHaveAttribute('aria-valuenow', '55');
				await divider.press('ArrowLeft');
			}
			await page
				.locator('.workspace-actions')
				.getByRole('button', { name: 'Ask research assistant', exact: true })
				.click();
			await expect(page.getByTestId('pending-source-context')).toHaveCount(2);
			await expect(page.getByTestId('selected-paper-context')).toHaveCount(0);
			await sendAgentMessage(page, 'Can I compare the tensile strengths under these conditions?');
			await expect(page.getByTestId('assistant-message')).toContainText(
				'material states are not equivalent'
			);
			expect(submitted!.source_contexts.map((source) => source.document_id)).toEqual([
				'doc_1',
				'doc_2'
			]);
			await page.getByRole('link', { name: 'methods in study B', exact: true }).click();
			await expect(paneB.getByTestId('markdown-active-source')).toContainText(papers[1].methods);
			await expect(paneB.getByTestId('markdown-active-source')).toBeInViewport();
			if (width > 820) {
				await paneB.getByTestId('markdown-paper-reader').evaluate((node) => {
					node.scrollTop = 900;
				});
				await expect(paneB.getByTestId('markdown-active-source')).not.toBeInViewport();
				await page.getByRole('link', { name: 'methods in study B', exact: true }).click();
				await expect(paneB.getByTestId('markdown-active-source')).toBeInViewport();
			}
			if (width >= 1100) {
				const left = (await paneA.boundingBox())!;
				const right = (await paneB.boundingBox())!;
				const chat = (await page.locator('.agent-pane').boundingBox())!;
				expect(left.x + left.width).toBeLessThanOrEqual(right.x);
				expect(right.x + right.width).toBeLessThanOrEqual(chat.x);
				const separator = page.getByRole('separator', { name: 'Resize conversation pane' });
				const box = (await separator.boundingBox())!;
				await page.mouse.move(box.x + 3, box.y + 250);
				await page.mouse.down();
				await page.mouse.move(box.x - 30, box.y + 250);
				await page.mouse.up();
				expect((await page.locator('.agent-pane').boundingBox())!.width).toBeGreaterThan(
					chat.width
				);
			}
			await page.mouse.move(0, 0);
			const closeSecondTab = tabs.getByRole('button', {
				name: `Close ${papers[1].title}`,
				exact: true
			});
			await closeSecondTab.scrollIntoViewIfNeeded();
			if (width <= 820) {
				await expect(closeSecondTab).toBeVisible();
			} else {
				await expect(closeSecondTab).toBeInViewport({ ratio: 1 });
			}
			if (screenshotDir)
				await page.screenshot({ path: join(screenshotDir, `document-tabs-${width}.png`) });
			if (width > 820)
				await page.getByRole('button', { name: 'Back to papers', exact: true }).click();
			await tabs.getByRole('tab', { name: papers[0].title }).focus();
			await tabs.getByRole('tab', { name: papers[0].title }).press('Delete');
			await expect(tabs.getByRole('tab')).toHaveCount(1);
			await expect(paneB).toBeVisible();
			await tabs.getByRole('tab').focus();
			await tabs.getByRole('tab').press('Delete');
			await expect(page).toHaveURL(new RegExp(`/workspaces/${workspaceId}/documents$`));
			await expect(page.locator('.paper-row')).toHaveCount(2);
			expect(reads.filter((read) => read === 'doc_1:content')).toHaveLength(1);
			expect(reads.filter((read) => read === 'doc_2:content')).toHaveLength(2);
			expect(sessionsCreated).toBe(1);
			expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
				true
			);
			expect(errors).toEqual([]);
		});
	}

	for (const width of [320, 1440]) {
		test(`edits and regenerates saved messages with versions at ${width}px`, async ({ page }) => {
			await page.setViewportSize({ width, height: 900 });
			const state = await mockMessageBranches(page);
			const errors: string[] = [];
			page.on('pageerror', (error) => errors.push(error.message));
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			const composer = page.getByRole('textbox', { name: 'Message', exact: true });
			await expect(page.getByTestId('user-message')).toContainText(state.question);
			await composer.fill('Keep this follow-up draft');
			await page.getByRole('button', { name: 'Edit message', exact: true }).click();
			const editor = page.getByRole('textbox', { name: 'Edit message', exact: true });
			await expect(editor).toBeFocused();
			await editor.fill('Temporary change');
			await editor.press('Escape');
			await expect(editor).toHaveCount(0);
			expect(state.sent).toHaveLength(0);
			await page.getByRole('button', { name: 'Edit message', exact: true }).click();
			await editor.fill('Compare only specimens tested at 293 K.');
			await editor.press('Shift+Enter');
			await editor.press('End');
			await editor.press('KeyA');
			await expect(editor).toHaveValue('Compare only specimens tested at 293 K.\na');
			await editor.fill('Compare only specimens tested at 293 K.');
			if (screenshotDir)
				await page.screenshot({ path: join(screenshotDir, `chat-edit-${width}.png`) });
			await editor.press('Enter');
			await expect(page.getByText('Revised comparison 1', { exact: true })).toBeVisible();
			expect(state.sent[0]).toMatchObject({
				message: 'Compare only specimens tested at 293 K.',
				branch_revision: true,
				source_contexts: [state.source]
			});
			await page.getByRole('button', { name: 'Regenerate response', exact: true }).click();
			await expect(page.getByText('Revised comparison 2', { exact: true })).toBeVisible();
			expect(state.sent[1].message).toBe(state.sent[0].message);
			expect(state.sent[1].source_contexts).toEqual([state.source]);
			await page.reload();
			await expect(page.getByText('Revised comparison 2', { exact: true })).toBeVisible();
			expect(state.original[0].content).toBe(state.question);
			expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
				true
			);
			await page.mouse.move(0, 0);
			if (screenshotDir)
				await page.screenshot({ path: join(screenshotDir, `chat-versions-${width}.png`) });
			expect(errors).toEqual([]);
		});
	}

	for (const width of [320, 768, 1440]) {
		test(`previews the conversation tree and continues from a saved checkpoint at ${width}px`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height: 900 });
			const state = await mockMessageBranches(page, { checkpoint: true });
			const errors: string[] = [];
			page.on('pageerror', (error) => errors.push(error.message));
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			const open = page.getByRole('button', { name: 'Conversation branches', exact: true });
			await open.click();
			const dialog = page.getByRole('dialog', { name: 'Conversation branches' });
			await expect(dialog).toBeVisible();
			await dialog.locator('[data-node-id="question"]').click();
			await expect(dialog.locator('.node-preview')).toContainText(state.question);
			expect(state.sent).toHaveLength(0);
			expect(state.requestIds).toHaveLength(0);
			await expectNoHorizontalOverflow(page);
			if (screenshotDir)
				await page.screenshot({
					path: join(screenshotDir, `conversation-tree-preview-${width}.png`)
				});
			await dialog.press('Escape');
			await expect(open).toBeFocused();
			await open.click();
			await dialog.locator('[data-node-id="question"]').click();
			await dialog.getByRole('button', { name: 'Switch to this point' }).click();
			await expect(page.getByText('Historical checkpoint', { exact: true })).toBeVisible();
			await expect(page.getByTestId('assistant-message')).toHaveCount(1);
			await expect(page.getByText('Check specimen orientation separately.')).toHaveCount(0);
			await page.reload();
			await expect(page.getByText('Historical checkpoint', { exact: true })).toBeVisible();
			await sendAgentMessage(page, 'Compare only specimens with matched heat treatment.');
			await expect(page.getByTestId('assistant-message').last()).toContainText(
				'Revised comparison 1'
			);
			await expect(page.getByText('Historical checkpoint', { exact: true })).toHaveCount(0);
			expect(state.sent).toHaveLength(1);
			expect(state.sent[0].message).toBe('Compare only specimens with matched heat treatment.');
			await open.click();
			await expect(dialog.locator('.tree-node')).toHaveCount(3);
			// Sample all nodes in one frame while the dialog enters and auto-fits.
			await expect
				.poll(() =>
					dialog.locator('.tree-node').evaluateAll((nodes) => {
						const bounds = Object.fromEntries(
							nodes.map((node) => [node.getAttribute('data-node-id'), node.getBoundingClientRect()])
						);
						return {
							branchesBelowRoot: bounds.question.bottom < bounds.later.top,
							siblingsAligned: Math.abs(bounds.later.top - bounds['branch_1-question'].top) < 3
						};
					})
				)
				.toEqual({ branchesBelowRoot: true, siblingsAligned: true });
			await dialog.getByRole('button', { name: 'Fit tree', exact: true }).click();
			const zoom = dialog.getByLabel('Tree zoom', { exact: true });
			await expect(zoom).toHaveText(/^\d+%$/);
			const fittedZoom = Number((await zoom.textContent())!.replace('%', ''));
			expect(fittedZoom).toBeGreaterThan(0);
			const viewportBox = (await dialog.locator('.tree-viewport').boundingBox())!;
			for (const node of await dialog.locator('.tree-node').all()) {
				const box = (await node.boundingBox())!;
				expect(box.x).toBeGreaterThanOrEqual(viewportBox.x - 1);
				expect(box.x + box.width).toBeLessThanOrEqual(viewportBox.x + viewportBox.width + 1);
				expect(box.y + box.height).toBeLessThanOrEqual(viewportBox.y + viewportBox.height + 1);
			}
			await dialog.getByRole('button', { name: 'Zoom in', exact: true }).click();
			expect(Number((await zoom.textContent())!.replace('%', ''))).toBeGreaterThan(fittedZoom);
			await dialog.getByRole('button', { name: 'Zoom out', exact: true }).click();
			await expect(zoom).toHaveText(`${fittedZoom}%`);
			await dialog.getByRole('button', { name: 'Fit tree', exact: true }).click();
			await page.mouse.move(0, 0);
			if (screenshotDir)
				await page.screenshot({
					path: join(screenshotDir, `conversation-tree-branched-${width}.png`)
				});
			await dialog.locator('[data-node-id="later"]').click();
			await dialog.getByRole('button', { name: 'Switch to this point' }).click();
			await expect(
				page.getByText('What about specimen orientation?', { exact: true })
			).toBeVisible();
			expect(errors).toEqual([]);
		});
	}

	test('edits a tree node into a branch and retries tree loading without losing a draft', async ({
		page
	}) => {
		const state = await mockMessageBranches(page, { failCreateOnce: true });
		await page.goto(`/workspaces/${workspaceId}/assistant`);
		const composer = page.getByRole('textbox', { name: 'Message', exact: true });
		await composer.fill('Keep this separate question');
		let fail = true;
		await page.route('**/conversations/*/tree', (route) =>
			fail ? route.abort('failed') : route.fallback()
		);
		await page.getByRole('button', { name: 'Conversation branches', exact: true }).click();
		const dialog = page.getByRole('dialog', { name: 'Conversation branches' });
		await expect(dialog.getByRole('alert')).toBeVisible();
		fail = false;
		await dialog.getByRole('button', { name: 'Refresh branches' }).click();
		await dialog.locator('[data-node-id="question"]').click();
		await dialog.getByRole('button', { name: 'Edit and branch', exact: true }).click();
		await dialog
			.getByRole('textbox', { name: 'Edit message', exact: true })
			.fill('Compare only tests performed at 293 K.');
		await dialog.getByRole('button', { name: 'Create branch and send' }).click();
		await expect(dialog.getByRole('alert')).toBeVisible();
		await expect(dialog.getByRole('textbox', { name: 'Edit message', exact: true })).toHaveValue(
			'Compare only tests performed at 293 K.'
		);
		await dialog.getByRole('button', { name: 'Create branch and send' }).click();
		await expect(page.getByTestId('assistant-message')).toContainText('Revised comparison 1');
		await expect(composer).toHaveValue('Keep this separate question');
		expect(state.branchModes).toEqual(['revise', 'revise']);
		expect(state.requestIds[0]).toBe(state.requestIds[1]);
		expect(state.sent[0].source_contexts).toEqual([state.source]);
	});

	test('recovers a failed branch request and retries a question without an answer', async ({
		page
	}) => {
		const state = await mockMessageBranches(page, { unanswered: true, failCreateOnce: true });
		await page.goto(`/workspaces/${workspaceId}/assistant`);
		await page.getByRole('button', { name: 'Regenerate response', exact: true }).click();
		await expect(page.getByRole('alert')).toBeVisible();
		expect(state.sent).toHaveLength(0);
		await page.getByRole('button', { name: 'Regenerate response', exact: true }).click();
		await expect(page.getByTestId('assistant-message')).toContainText('Revised comparison 1');
		expect(state.requestIds[0]).toBe(state.requestIds[1]);
		expect(state.sent).toHaveLength(1);
	});

	test('keeps the saved version after a failed regeneration and retries with its Source context', async ({
		page
	}) => {
		const state = await mockMessageBranches(page, { failCreateOnce: true });
		await page.goto(`/workspaces/${workspaceId}/assistant`);
		await page.getByRole('button', { name: 'Regenerate response', exact: true }).click();
		await expect(page.getByRole('alert')).toBeVisible();
		await page.reload();
		await expect(page.getByText('Original comparison', { exact: true })).toBeVisible();
		await expect(page.getByRole('button', { name: 'Next version', exact: true })).toHaveCount(0);
		await expect(page.getByText('Unsent revision', { exact: true })).toHaveCount(0);
		await expect(page.getByRole('button', { name: 'Send revision', exact: true })).toHaveCount(0);
		await page.getByRole('button', { name: 'Regenerate response', exact: true }).click();
		await expect(page.getByText('Revised comparison 1', { exact: true })).toBeVisible();
		expect(state.sent).toHaveLength(1);
		expect(state.sent[0].source_contexts).toEqual([state.source]);
	});

	for (const condition of ['running', 'approval'] as const) {
		test(`disables saved message changes during ${condition}`, async ({ page }) => {
			await mockMessageBranches(page, { condition });
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			await expect(page.getByRole('button', { name: 'Edit message', exact: true })).toBeDisabled();
			await expect(
				page.getByRole('button', { name: 'Regenerate response', exact: true })
			).toBeDisabled();
			await page.getByRole('button', { name: 'Conversation branches', exact: true }).click();
			const dialog = page.getByRole('dialog', { name: 'Conversation branches' });
			const expectedTaskLabel = condition === 'running' ? 'Working' : 'Awaiting approval';
			await expect(
				dialog.locator('.tree-node').filter({ hasText: expectedTaskLabel })
			).toBeVisible();
			await expect(dialog.locator('.node-preview')).toContainText(expectedTaskLabel);
		});
	}

	test('opens the same conversation tree inside the document split workspace', async ({ page }) => {
		await page.setViewportSize({ width: 1440, height: 900 });
		await mockMessageBranches(page, { checkpoint: true });
		await page.goto(`/workspaces/${workspaceId}/documents/${documentId}`);
		await page
			.locator('.reader-header')
			.getByRole('button', { name: /Ask research assistant/ })
			.click();
		await page
			.locator('.agent-pane')
			.getByRole('button', { name: 'Conversation branches' })
			.click();
		const dialog = page.getByRole('dialog', { name: 'Conversation branches' });
		await expect(dialog.locator('.tree-node')).toHaveCount(2);
		await dialog.locator('[data-node-id="question"]').click();
		await dialog.getByRole('button', { name: 'Switch to this point' }).click();
		await expect(
			page.locator('.agent-pane').getByText('Historical checkpoint', { exact: true })
		).toBeVisible();
		await expect(page.locator('.document-reader-root')).toBeVisible();
	});

	for (const width of [320, 768, 1024, 1440]) {
		test(`browses and filters workspace papers at ${width}px`, async ({ page }) => {
			await page.setViewportSize({ width, height: 900 });
			const requests: URL[] = [];
			await page.route(
				new RegExp(`/api/v1/workspaces/${workspaceId}/documents/profiles(?:\\?.*)?$`),
				(route) => {
					const requestUrl = new URL(route.request().url());
					requests.push(requestUrl);
					const offset = Number(requestUrl.searchParams.get('offset') ?? 0);
					const filtered = Boolean(
						requestUrl.searchParams.get('query') || requestUrl.searchParams.get('doc_type')
					);
					const empty = requestUrl.searchParams.get('query') === 'missing';
					const items = empty
						? []
						: Array.from({ length: filtered || offset ? 1 : 25 }, (_, index) => ({
								...documentProfile(),
								document_id: `doc_${offset + index + 1}`,
								description: `LPBF heat-treatment study ${offset + index + 1}`
							}));
					return route.fulfill(
						json({
							...documentProfiles(),
							items,
							count: items.length,
							total: empty ? 0 : filtered ? 1 : 26,
							summary: { total_documents: 26, by_doc_type: {}, warnings: [] }
						})
					);
				}
			);
			await page.goto(`/workspaces/${workspaceId}/documents`);
			await expect(page.locator('.paper-row')).toHaveCount(25);
			await expect(page.locator('.paper-list-head')).toContainText('Paper');
			await expect(page.locator('.paper-list-head')).toContainText('Parsing status');
			await expect(page.locator('.paper-list-head')).toContainText('Pages');
			await expect(page.locator('.papers-page input[type=checkbox]')).toHaveCount(0);
			await expect(page.getByRole('button', { name: 'Apply filters', exact: true })).toHaveCount(0);
			await page.getByRole('button', { name: 'Next', exact: true }).click();
			await expect(page.locator('.paper-row')).toHaveCount(1);
			await expect(page.locator('.paper-row')).toContainText('study 26');
			await page.locator('#paper-search').fill('LPBF');
			await expect.poll(() => requests.at(-1)?.searchParams.get('query')).toBe('LPBF');
			await expect(page.locator('.paper-row')).toContainText('study 1');
			expect(requests.at(-1)?.searchParams.get('offset')).toBe('0');
			await page.locator('#paper-type-filter').selectOption('review');
			await expect.poll(() => requests.at(-1)?.searchParams.get('doc_type')).toBe('review');
			expect(requests.at(-1)?.searchParams.get('query')).toBe('LPBF');
			await page.locator('#paper-search').fill('missing');
			await expect(page.getByRole('heading', { name: 'No matching papers' })).toBeVisible();
			await page.locator('#paper-search').fill('');
			await page.locator('#paper-type-filter').selectOption('');
			await expect(page.locator('.paper-row')).toHaveCount(25);
			expect(await visibleElementsFitViewport(page, '.paper-row, .paper-filters')).toBe(true);
			if (screenshotDir)
				await page.screenshot({ path: join(screenshotDir, `papers-browse-${width}.png`) });
			await page.locator('.paper-row').first().focus();
			await page.keyboard.press('Enter');
			await expect(page).toHaveURL(new RegExp(`/workspaces/${workspaceId}/documents/doc_1$`));
			await expect(page.locator('.document-reader-root')).toBeVisible();
			await page.locator('.library-link').click();
			await expect(page).toHaveURL(new RegExp(`/workspaces/${workspaceId}/documents$`));
			await expect(page.locator('.document-workspace.expanded')).toHaveCount(0);
			await expect(page.locator('.site-header')).toBeVisible();
			await expect(page.locator('.document-workspace.expanded')).toHaveCount(0);
			await expect(page.locator('.agent-pane')).toHaveCount(0);
			await expect(page.locator('.paper-row')).toHaveCount(25);
		});
	}

	test('keeps the latest paper search and retries its failed first page', async ({ page }) => {
		let releaseOld: () => void = () => {};
		const oldResponse = new Promise<void>((resolve) => {
			releaseOld = resolve;
		});
		let fail = true;
		await page.route(
			new RegExp(`/api/v1/workspaces/${workspaceId}/documents/profiles(?:\\?.*)?$`),
			async (route) => {
				const requestUrl = new URL(route.request().url());
				const query = requestUrl.searchParams.get('query');
				if (query === 'old') await oldResponse;
				if (query === 'failed' && fail) return route.fulfill({ status: 503, body: 'Unavailable' });
				const result = documentProfiles();
				result.items[0].description = query || 'Paper A';
				return route.fulfill(json(result));
			}
		);
		await page.goto(`/workspaces/${workspaceId}/documents`);
		await expect(page.locator('.paper-row')).toHaveCount(1);
		await page.locator('#paper-search').fill('old');
		await page.waitForRequest(
			(request) => new URL(request.url()).searchParams.get('query') === 'old'
		);
		await page.locator('#paper-search').fill('latest');
		await expect(page.locator('.paper-row')).toContainText('latest');
		const completedOld = page.waitForResponse(
			(response) => new URL(response.url()).searchParams.get('query') === 'old'
		);
		releaseOld();
		await completedOld;
		await expect(page.locator('.paper-row')).toContainText('latest');
		await page.locator('#paper-search').fill('failed');
		await expect(page.locator('.papers-page [role=alert]')).toBeVisible();
		fail = false;
		const retry = page.waitForRequest(
			(request) => new URL(request.url()).searchParams.get('query') === 'failed'
		);
		await page.locator('.papers-page').getByRole('button', { name: 'Retry', exact: true }).click();
		expect(new URL((await retry).url()).searchParams.get('offset')).toBe('0');
		await expect(page.locator('.paper-row')).toContainText('failed');
	});

	for (const width of [390, 1440]) {
		test(`selects several source blocks and requests related passages at ${width}px`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height: 900 });
			const errors: string[] = [];
			page.on('pageerror', (error) => errors.push(error.message));
			await page.route(
				`**/api/v1/workspaces/${workspaceId}/documents/${documentId}/markdown`,
				(route) =>
					route.fulfill(
						json({
							...documentMarkdown(),
							source_map: [
								...documentMarkdown().source_map,
								{
									...documentMarkdown().source_map[0],
									markdown_anchor: 'block-results',
									artifact_id: 'results',
									block_id: 'results',
									page: 3,
									heading_path: 'Results'
								}
							]
						})
					)
			);
			let sent: Record<string, unknown> | null = null;
			let messages: ReturnType<typeof agentMessage>[] = [];
			await page.route(`**/api/v1/conversations/${sessionId}/messages`, (route) => {
				if (route.request().method() === 'GET')
					return route.fulfill(json({ items: messages, feedback: [], pending_approval: null }));
				sent = route.request().postDataJSON();
				messages = [
					agentMessage('blocks_user', 'user', String(sent!.message), {
						source_contexts: sent!.source_contexts as []
					}),
					agentMessage(
						'blocks_answer',
						'assistant',
						'The [Results section](/workspaces/col_123/documents/doc_1?source_ref=results) also specifies the EIS measurement method.'
					)
				];
				return route.fulfill(sseTurn({ messages }));
			});
			await page.goto(`/workspaces/${workspaceId}/documents/${documentId}`);
			const blocks = page.locator('.source-selectable');
			await expect(blocks).toHaveCount(2);
			await expect(page.locator('.source-selection input[type="checkbox"]')).toHaveCount(0);
			const firstBlock = (await blocks.nth(0).boundingBox())!;
			await page.mouse.move(firstBlock.x + 4, firstBlock.y + 10);
			await page.mouse.down();
			await page.mouse.move(firstBlock.x + 140, firstBlock.y + 10, { steps: 8 });
			await page.mouse.up();
			expect(
				await page.evaluate(() => window.getSelection()?.toString().length ?? 0)
			).toBeGreaterThan(0);
			const keyboardSelection = blocks.nth(0).getByRole('button', { name: 'Select source block' });
			await expect(keyboardSelection).toHaveAttribute('aria-pressed', 'false');
			await page.evaluate(() => window.getSelection()?.removeAllRanges());
			await keyboardSelection.focus();
			await keyboardSelection.press('Space');
			await expect(keyboardSelection).toHaveAttribute('aria-pressed', 'true');
			await blocks.nth(1).click();
			await page
				.locator('.reader-header')
				.getByRole('button', { name: /Ask research assistant/ })
				.click();
			const panel = page.locator('.agent-pane');
			await expect(panel.getByTestId('pending-source-context')).toHaveCount(2);
			const group = panel.locator('.source-group');
			await expect(group).toHaveCount(1);
			await expect(group).not.toHaveAttribute('open', '');
			await expect(panel.getByTestId('pending-source-context').first()).not.toBeVisible();
			await expect(group.locator('summary')).toContainText('2 passages');
			await expectNoHorizontalOverflow(page);
			if (screenshotDir)
				await page.screenshot({ path: join(screenshotDir, `source-attachments-${width}.png`) });
			await group.locator('summary').click();
			await expect(panel.getByTestId('pending-source-context').first()).toBeVisible();
			await panel
				.getByTestId('pending-source-context')
				.last()
				.getByRole('button', { name: 'Remove source context' })
				.click();
			await expect(panel.getByTestId('pending-source-context')).toHaveCount(1);
			await panel.getByRole('button', { name: 'Clear all passages' }).click();
			await expect(panel.getByTestId('pending-source-attachments')).toHaveCount(0);
			if (width <= 820) await panel.getByRole('button', { name: 'Back to papers' }).click();
			await expect(keyboardSelection).toHaveAttribute('aria-pressed', 'false');
			await blocks.nth(0).click();
			await blocks.nth(1).click();
			if (width <= 820)
				await page
					.locator('.reader-header')
					.getByRole('button', { name: /Ask research assistant/ })
					.click();
			await expect(
				panel.getByRole('checkbox', { name: 'Check related sections in these papers' })
			).toBeChecked();
			await sendAgentMessage(page, 'Explain how these observations relate');
			await expect(panel.getByRole('link', { name: 'Results section', exact: true })).toBeVisible();
			expect(sent!.message).toContain('other relevant sections');
			expect(
				(sent!.source_contexts as { source_ref: string }[]).map((source) => source.source_ref)
			).toEqual(['abstract', 'results']);
			await expect(panel.getByTestId('pending-source-context')).toHaveCount(0);
			await expect(panel.locator('.message-sources')).not.toHaveAttribute('open', '');
			await expect(panel.locator('.message-source').first()).not.toBeVisible();
			await panel.locator('.message-sources summary').click();
			await expect(panel.locator('.message-source')).toHaveCount(2);
			await expect(panel.locator('.message-source').first()).toBeVisible();
			await expect(panel.locator('.message-source').last()).toHaveAttribute(
				'href',
				/source_ref=results/
			);
			await panel.locator('.message-sources summary').click();
			await expect(
				blocks.nth(0).getByRole('button', { name: 'Select source block', includeHidden: true })
			).toHaveAttribute('aria-pressed', 'false');
			if (width > 820) await expect(page.locator('.document-reader-root')).toBeVisible();
			await expect(page).toHaveURL(new RegExp(`/documents/${documentId}$`));
			await page.mouse.move(0, 0);
			if (screenshotDir)
				await page.screenshot({ path: join(screenshotDir, `source-citations-${width}.png`) });
			await panel.getByRole('link', { name: 'Results section', exact: true }).click();
			await expect(page).toHaveURL(/source_ref=results/);
			if (width > 820)
				await expect(
					panel.getByRole('link', { name: 'Results section', exact: true })
				).toBeVisible();
			expect(errors).toEqual([]);
		});
	}

	for (const width of [320, 768, 1024, 1440]) {
		test(`uses a compact conversation title and named Workspace at ${width}px`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height: 900 });
			const name = '316L LPBF processing, heat treatment and microstructure comparison literature';
			const question =
				'Compare the heat-treatment conditions and reported grain sizes across these LPBF papers';
			const answer =
				'Compare alloy state, heat treatment and grain-size measurements before combining results.';
			let messages: ReturnType<typeof agentMessage>[] = [];
			const pageErrors: string[] = [];
			page.on('pageerror', (error) => pageErrors.push(error.message));
			await page.route(`**/api/v1/conversations/${sessionId}/messages`, (route) => {
				if (route.request().method() === 'GET')
					return route.fulfill(json({ items: messages, feedback: [], pending_approval: null }));
				messages = [
					agentMessage('question', 'user', question),
					agentMessage('answer', 'assistant', answer)
				];
				const turn = {
					messages,
					status: 'completed',
					completion_reason: 'model_answer',
					pending_approval: null,
					error_code: null,
					warnings: []
				};
				return route.fulfill(sseTurn(turn));
			});
			await page.route(
				(url) => ['/api/v1/workspaces', `/api/v1/workspaces/${workspaceId}`].includes(url.pathname),
				(route) => {
					const record = { ...workspace(), name };
					return route.fulfill(
						json(
							new URL(route.request().url()).pathname.endsWith(workspaceId)
								? record
								: { items: [record] }
						)
					);
				}
			);
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
			await expect(page.locator('.conversation-header')).toHaveCount(0);
			const context = page.locator('#assistant-workspace-context');
			const nameLink = context.getByRole('link', { name, exact: true });
			await expect(nameLink).toBeVisible();
			await expect(nameLink).toHaveAttribute('title', name);
			await expect(nameLink).toHaveAttribute('href', `/workspaces/${workspaceId}`);
			await expect(context).not.toContainText(workspaceId);
			await sendAgentMessage(page, question);
			await expect(page.getByText(answer, { exact: true })).toBeVisible();
			await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
			const toolbar = page.locator('.conversation-header');
			await expect(toolbar.getByRole('heading', { name: question, exact: true })).toBeVisible();
			await expect(toolbar).not.toContainText('Research Agent');
			expect((await toolbar.boundingBox())!.height).toBeLessThanOrEqual(48);
			expect(
				(await nameLink.boundingBox())!.x + (await nameLink.boundingBox())!.width
			).toBeLessThanOrEqual(width);
			await expect(page.getByRole('button', { name: 'Send', exact: true })).toBeVisible();
			await page.mouse.move(0, 0);
			if (screenshotDir)
				await page.screenshot({
					path: join(screenshotDir, `research-agent-named-workspace-${width}.png`)
				});
			await page.goto(`/workspaces/${workspaceId}/assistant?objective_id=${objectiveId}`);
			await expect(
				page.getByRole('link', { name: 'Open selected objective', exact: true })
			).toHaveAttribute('href', `/workspaces/${workspaceId}/objectives/${objectiveId}`);
			expect(pageErrors).toEqual([]);
		});
	}

	for (const width of [320, 768, 1024, 1440]) {
		for (const theme of ['light', 'dark']) {
			test(`renders research tables and equations at ${width}px in ${theme} theme`, async ({
				page
			}) => {
				await page.setViewportSize({ width, height: 1000 });
				await page.addInitScript((theme) => {
					localStorage.setItem('retrieval.theme', theme);
					localStorage.setItem('lens.chatSession.user_1:col_123', 'chat_1');
				}, theme);
				const errors: string[] = [];
				page.on('pageerror', (error) => errors.push(error.message));
				const prompt =
					'Compare the reported LPBF 316L tensile results and explain the energy calculation.';
				const answer = [
					'## LPBF 316L comparison',
					'',
					String.raw`The reported $\sigma_\mathrm{UTS}$ values require comparable material states and test directions.`,
					'',
					'| Paper | Material state | Power (W) | Speed (mm/s) | Energy (J/mm3) | UTS (MPa) | Test direction |',
					'| :--- | :--- | ---: | ---: | ---: | ---: | :--- |',
					'| Paper A | As built | 200 | 800 | 62.5 | **610** | Vertical |',
					'| Paper B | Stress relieved | 200 | 1000 | 50.0 | **580** | Horizontal |',
					'',
					'### Energy calculation',
					'',
					String.raw`With hatch spacing \(h = 0.10\,\mathrm{mm}\) and layer thickness \(t = 0.04\,\mathrm{mm}\):`,
					'',
					'$$',
					String.raw`E_v = \frac{P}{vht} = \frac{200}{800\times0.10\times0.04} = 62.5\,\mathrm{J/mm^3}`,
					'$$',
					'',
					'> Different post-processing and test directions prevent attributing the strength difference to energy density alone.',
					'',
					'1. Match material state and test direction.',
					'2. Verify the reported measurements against the [paper Source](/workspaces/col_123/documents/doc_1?view=parsed-paper).',
					'',
					'```python',
					'energy_density = power / (scan_speed * hatch_spacing * layer_thickness)',
					'```'
				].join('\n');
				const messages = [
					agentMessage('md_user', 'user', prompt),
					agentMessage('md_answer', 'assistant', answer)
				];
				let saved = false;
				await page.route('**/api/v1/conversations/chat_1/messages', (route) => {
					if (route.request().method() === 'GET')
						return route.fulfill(
							json({
								items: saved ? messages : [],
								feedback: [],
								pending_approval: null
							})
						);
					saved = true;
					const turn = {
						messages,
						status: 'completed',
						completion_reason: 'model_answer',
						warnings: [],
						pending_approval: null,
						error_code: null
					};
					return route.fulfill(sseTurn(turn));
				});
				await page.goto('/workspaces/col_123/assistant');
				await sendAgentMessage(page, prompt);
				const reply = page.getByTestId('assistant-message').last();
				await expect(reply.getByRole('cell', { name: '610', exact: true })).toBeVisible();
				await expect(reply.locator('math')).toHaveCount(4);
				await expect(reply.locator('.katex-error')).toHaveCount(0);
				await expect(reply.locator('ol > li')).toHaveCount(2);
				await expect(reply.locator('pre code')).toContainText('energy_density = power');
				await page.evaluate(() => document.fonts.ready);
				expect(
					await page.evaluate(() =>
						[...document.fonts].some(
							(font) => font.family.startsWith('KaTeX') && font.status === 'loaded'
						)
					)
				).toBe(true);
				const bounds = await reply.getByTestId('message-content').evaluate((element) => ({
					width: element.getBoundingClientRect().width,
					parent: element.parentElement!.getBoundingClientRect().width,
					document: document.documentElement.scrollWidth,
					viewport: window.innerWidth
				}));
				expect(bounds.width).toBeLessThanOrEqual(bounds.parent + 1);
				expect(bounds.document).toBeLessThanOrEqual(bounds.viewport + 1);
				const table = reply.getByRole('region', { name: 'Response table' });
				if (width <= 768) {
					const widths = await table.evaluate((element) => ({
						inner: element.scrollWidth,
						outer: element.clientWidth
					}));
					expect(widths.inner).toBeGreaterThan(widths.outer);
					await table.focus();
					await page.keyboard.press('ArrowRight');
					await expect
						.poll(() => table.evaluate((element) => element.scrollLeft))
						.toBeGreaterThan(0);
				}
				await page.reload();
				await expect(reply.getByRole('table')).toBeVisible();
				await expect(reply.locator('math')).toHaveCount(4);
				await reply.getByRole('heading', { name: 'LPBF 316L comparison' }).scrollIntoViewIfNeeded();
				await page.evaluate(() => document.fonts.ready);
				if (screenshotDir)
					await page.screenshot({
						path: join(screenshotDir, `research-markdown-${width}-${theme}.png`)
					});
				expect(errors).toEqual([]);
			});
		}
	}

	test('waits for a delayed logout before completing a new sign-in', async ({ page }) => {
		let finish!: () => void;
		const completion = new Promise<void>((resolve) => {
			finish = resolve;
		});
		let logins = 0;
		await page.route('**/user-api/v1/logout', async (route) => {
			await completion;
			return route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({ ok: true })
			});
		});
		await page.route('**/user-api/v1/login', (route) => {
			logins += 1;
			return route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({
					user_id: 'user_2',
					email: 'second@example.test',
					display_name: 'Second Researcher'
				})
			});
		});
		try {
			await page.goto('/');
			await page.getByRole('button', { name: /^Account menu:/ }).click();
			await page.getByRole('button', { name: 'Log out', exact: true }).click();
			await expect(page).toHaveURL(/\/login$/);
			await page.locator('#auth-email').fill('second@example.test');
			await page.locator('#auth-password').fill('test-only');
			await page.getByRole('button', { name: 'Sign in', exact: true }).click();
			await expect(page.getByRole('button', { name: 'Signing in...', exact: true })).toBeDisabled();
			expect(logins).toBe(0);
			finish();
			await expect(page.getByRole('button', { name: /^Account menu:/ })).toBeVisible();
			expect(logins).toBe(1);
			expect(new URL(page.url()).pathname).toBe('/');
		} finally {
			finish();
		}
	});

	test('recovers a lost PDF upload on a plain HTTP installation', async ({ page, baseURL }) => {
		let uploads = 0;
		let preparations = 0;
		await page.route('http://review.lens.test/**', async (route) => {
			const url = new URL(route.request().url());
			if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/user-api/'))
				return route.fallback();
			const response = await route.fetch({
				url: new URL(`${url.pathname}${url.search}`, baseURL).toString()
			});
			return route.fulfill({ response });
		});
		await page.route('**/api/v1/workspaces/col_123/documents*', async (route) => {
			if (route.request().method() !== 'POST') return route.fallback();
			uploads += 1;
			if (uploads === 1) return route.abort('failed');
			expect(new URL(route.request().url()).searchParams.get('reuse_existing')).toBe('true');
			return route.fulfill(json(uploadedFile('uploaded')));
		});
		await page.route('**/api/v1/workspaces/col_123/documents/doc_1/preparation', (route) => {
			preparations += 1;
			return route.fulfill(
				json({ ...preparationState(), document_id: documentId, status: 'processing' })
			);
		});
		await page.goto('http://review.lens.test/workspaces/col_123/assistant');
		await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
		expect(
			await page.evaluate(() => ({ secure: isSecureContext, subtle: typeof crypto.subtle }))
		).toEqual({ secure: false, subtle: 'undefined' });
		await page.getByLabel('Choose PDF papers').setInputFiles({
			name: 'LPBF-study.pdf',
			mimeType: 'application/pdf',
			buffer: Buffer.from('%PDF-1.7')
		});
		await page.getByRole('button', { name: 'Upload and prepare 1 paper', exact: true }).click();
		await page.getByRole('button', { name: 'Retry failed paper', exact: true }).click();
		await expect(page.getByText('Preparation queued', { exact: true })).toBeVisible();
		expect(preparations).toBe(1);
		if (screenshotDir)
			await page.screenshot({ path: join(screenshotDir, 'http-upload-recovered.png') });
	});

	for (const width of [390, 1440]) {
		test(`restores a pending Operation and approves it after reload at ${width}px`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height: 900 });
			await page.addInitScript(() =>
				localStorage.setItem('lens.chatSession.user_1:col_123', 'chat_1')
			);
			const initial = agentTurn('Create the reviewed LPBF research question', 4);
			const taskId = 'task_reviewed_question';
			const operation = {
				...initial.pending_approval!,
				operation_id: 'op_reviewed_question',
				task_id: taskId
			};
			const conversation = { ...chatSession(), current_task_id: taskId };
			let decisions = 0;
			const approved = approvedAgentTurn('call_write_1');
			const currentMessages = () =>
				decisions ? [...initial.messages, ...approved.messages] : initial.messages;
			registerTaskFixture(
				taskId,
				'Create the reviewed LPBF research question',
				{
					messages: currentMessages(),
					status: 'approval_required',
					pending_approval: operation,
					checkpoint_revision: 1
				},
				sessionId
			);
			await page.route('**/api/v1/conversations/chat_1/messages', (route) =>
				route.fulfill(
					json({
						conversation,
						items: currentMessages(),
						active_tasks: []
					})
				)
			);
			await page.route(`**/api/v1/conversations/chat_1/tasks/${taskId}`, (route) =>
				route.fulfill(
					json({
						task_id: taskId,
						conversation_id: sessionId,
						status: decisions ? 'completed' : 'approval_required',
						checkpoint_revision: decisions ? 3 : 1,
						active_operation: decisions ? null : operation,
						started_at: now(),
						updated_at: now()
					})
				)
			);
			await page.route(`**/api/v1/conversations/chat_1/tasks/${taskId}/events?*`, (route) =>
				route.fulfill({ contentType: 'text/event-stream', body: '' })
			);
			await page.route(
				`**/api/v1/conversations/chat_1/tasks/${taskId}/operations/${operation.operation_id}/decision`,
				(route) => {
					expect(route.request().method()).toBe('POST');
					expect(route.request().postDataJSON()).toMatchObject({
						decision: 'approved',
						arguments_digest: operation.arguments_digest
					});
					decisions += 1;
					const fixture = taskFixtures.get(taskId);
					if (fixture) {
						fixture.turn = {
							...fixture.turn,
							status: 'completed',
							pending_approval: null,
							messages: currentMessages(),
							checkpoint_revision: 3
						};
						fixture.finalMessageId = 'msg_assistant_approved';
					}
					return route.fulfill(json({ task_id: taskId, status: 'approved' }));
				}
			);
			await page.goto('/workspaces/col_123/assistant');
			const approve = page.getByRole('button', { name: 'Approve and create', exact: true });
			await expect(approve).toBeVisible();
			await page.reload();
			await approve.click();
			await expect(
				page.getByText('The objective candidate was created for your review.', { exact: false })
			).toBeVisible();
			await expect(approve).toHaveCount(0);
			expect(decisions).toBe(1);
		});
	}

	test('signing out in another tab prevents late replies from restoring private history', async ({
		page,
		context
	}) => {
		const privateQuestion = 'Unpublished alloy treatment comparison';
		await page.addInitScript(() =>
			localStorage.setItem('lens.chatSession.user_1:col_123', 'chat_1')
		);
		let finish!: () => void;
		const completion = new Promise<void>((resolve) => {
			finish = resolve;
		});
		await page.route(`**/api/v1/conversations/${sessionId}/messages`, async (route) => {
			if (route.request().method() === 'GET')
				return route.fulfill(json({ items: [], pending_approval: null, feedback: [] }));
			await completion;
			return route.fulfill(
				sseTurn({
					status: 'completed',
					completion_reason: 'model_answer',
					warnings: [],
					messages: [
						agentMessage('private_user', 'user', privateQuestion),
						agentMessage('private_answer', 'assistant', 'Private comparison finished after logout')
					],
					pending_approval: null,
					error_code: null
				})
			);
		});
		const other = await context.newPage();
		await mockApis(other);
		await other.route('**/user-api/v1/logout', (route) => route.fulfill(json({})));
		try {
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
			await sendAgentMessage(page, privateQuestion);
			await expect(page.getByTestId('research-progress')).toBeVisible();
			await other.goto('/');
			await other.getByRole('button', { name: /^Account menu:/ }).click();
			await other.getByRole('button', { name: 'Log out', exact: true }).click();
			await expect(other).toHaveURL(/\/login$/);
			finish();
			await expect(page).toHaveURL(/\/login$/);
			await expect(
				page.getByText('Private comparison finished after logout', { exact: true })
			).toHaveCount(0);
			expect(
				await page.evaluate(() => localStorage.getItem('lens.chatSessionHistory.user_1:col_123'))
			).toBeNull();
		} finally {
			finish();
			await other.close();
		}
	});

	for (const width of [320, 768, 1024, 1440]) {
		test(`saves, edits and withdraws answer feedback at ${width}px`, async ({ page }) => {
			await page.setViewportSize({ width, height: 900 });
			const errors: string[] = [];
			page.on('pageerror', (error) => errors.push(error.message));
			let feedback: ChatMessageFeedback | null = null;
			let failNext = false;
			let releaseSave: (() => void) | undefined;
			let holdSave = false;
			await page.addInitScript(() =>
				localStorage.setItem('lens.chatSession.user_1:col_123', 'chat_1')
			);
			await page.route(`**/api/v1/conversations/${sessionId}/messages`, (route) =>
				route.fulfill(
					json({
						conversation: chatSession(),
						items: [
							agentMessage(
								'question',
								'user',
								'Can I compare the tensile strength of these LPBF studies?'
							),
							agentMessage(
								'answer',
								'assistant',
								'The studies used different tensile test temperatures. Compare results measured under matching conditions before attributing the strength difference to heat treatment.',
								{ can_rate: true, my_feedback: feedback }
							)
						],
						active_tasks: []
					})
				)
			);
			await page.route(
				`**/api/v1/conversations/${sessionId}/messages/answer/feedback`,
				async (route) => {
					if (route.request().method() === 'DELETE') {
						feedback = null;
						return route.fulfill({ status: 204 });
					}
					expect(route.request().method()).toBe('PUT');
					const input = route.request().postDataJSON() as ChatFeedbackInput;
					if (holdSave)
						await new Promise<void>((resolve) => {
							releaseSave = resolve;
						});
					if (failNext) {
						failNext = false;
						return route.fulfill(json({ detail: 'Temporary failure' }, 503));
					}
					feedback = input.rating
						? {
								feedback_id: feedback?.feedback_id ?? 'feedback-1',
								message_id: 'answer',
								conversation_id: sessionId,
								user_id: 'user_1',
								rating: input.rating,
								reason: input.reason ?? null,
								comment: input.comment ?? null,
								response_digest: 'a'.repeat(64),
								created_at: feedback?.created_at ?? now(),
								updated_at: now()
							}
						: null;
					await route.fulfill(json(feedback));
				}
			);
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			const answer = page.getByTestId('assistant-message');
			const helpful = answer.getByRole('button', { name: 'Helpful', exact: true });
			const unhelpful = answer.getByRole('button', { name: 'Not helpful', exact: true });
			await expect(page.getByTestId('message-feedback')).toHaveCount(1);
			await helpful.click();
			await expect(helpful).toHaveAttribute('aria-pressed', 'true');
			await helpful.click();
			await expect(helpful).toHaveAttribute('aria-pressed', 'false');
			await unhelpful.click();
			const reason = answer.getByLabel('What could be better?');
			const comment = answer.getByLabel('Additional feedback (optional)');
			await expect(comment).toBeFocused();
			await reason.selectOption('incomplete');
			await comment.fill('Please name the test temperatures and link to the original sources.');
			holdSave = true;
			failNext = true;
			await answer.getByRole('button', { name: 'Save', exact: true }).click();
			await expect(helpful).toBeDisabled();
			await expect(answer.getByRole('status')).toHaveText('Saving...');
			await expect.poll(() => Boolean(releaseSave)).toBe(true);
			holdSave = false;
			releaseSave!();
			await expect(answer.getByRole('alert')).toHaveText(
				'Could not save feedback. Please try again.'
			);
			await expect(comment).toHaveValue(
				'Please name the test temperatures and link to the original sources.'
			);
			await expect(unhelpful).toHaveAttribute('aria-pressed', 'true');
			await answer.getByRole('button', { name: 'Save', exact: true }).click();
			await expect(comment).toHaveCount(0);
			await page.reload();
			await expect(unhelpful).toHaveAttribute('aria-pressed', 'true');
			await answer.getByRole('button', { name: 'Edit feedback' }).click();
			await expect(reason).toHaveValue('incomplete');
			await expect(comment).toHaveValue(
				'Please name the test temperatures and link to the original sources.'
			);
			await expectNoHorizontalOverflow(page);
			await expect(answer.getByRole('button', { name: 'Save', exact: true })).toBeInViewport();
			if (screenshotDir)
				await page.screenshot({
					path: join(screenshotDir, `answer-feedback-${width}.png`),
					fullPage: true
				});
			await comment.fill('This is an unsaved change.');
			await comment.press('Escape');
			await expect(answer.getByRole('button', { name: 'Edit feedback' })).toBeFocused();
			await answer.getByRole('button', { name: 'Edit feedback' }).click();
			await expect(comment).toHaveValue(
				'Please name the test temperatures and link to the original sources.'
			);
			await helpful.click();
			await expect(helpful).toHaveAttribute('aria-pressed', 'true');
			await answer.getByRole('button', { name: 'Edit feedback' }).click();
			await expect(reason).toHaveCount(0);
			await expect(comment).toHaveValue('');
			await helpful.click();
			await expect(helpful).toHaveAttribute('aria-pressed', 'false');
			await page.reload();
			await expect(unhelpful).toHaveAttribute('aria-pressed', 'false');
			await expect(helpful).toHaveAttribute('aria-pressed', 'false');
			expect(errors).toEqual([]);
		});
	}

	for (const [width, height] of [
		[390, 844],
		[375, 667],
		[390, 540],
		[1440, 900]
	]) {
		test(`keeps composed research context and Send reachable at ${width}x${height}`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height });
			await page.addInitScript(() =>
				sessionStorage.setItem(
					'lens.chatSourceContext.user_1:col_123',
					JSON.stringify({
						contexts: [
							{
								resource_ref: { resource_type: 'source', resource_id: 'doc_1:results', href: null },
								workspace_id: 'col_123',
								document_id: 'doc_1',
								document_title:
									'Effect of post-build heat treatment on the microstructure and tensile properties of LPBF alloys',
								source_kind: 'text_window',
								source_ref: 'results',
								page: 3,
								quote:
									'The measured grain size and tensile strength depend on both processing conditions and subsequent heat treatment. Compare samples with equivalent measurement conditions.',
								heading_path: 'Results and discussion',
								quote_truncated: false
							}
						]
					})
				)
			);
			let sent: Record<string, unknown> | null = null;
			let messages: Record<string, unknown>[] = [];
			await page.route(`**/api/v1/conversations/${sessionId}/messages`, async (route) => {
				if (route.request().method() === 'GET')
					return route.fulfill(json({ items: messages, feedback: [], pending_approval: null }));
				sent = route.request().postDataJSON();
				messages = [
					agentMessage('composed_user', 'user', String(sent?.message), {
						source_contexts: (sent?.source_contexts ?? []) as []
					}),
					agentMessage('composed_answer', 'assistant', 'Comparison request received.')
				];
				return route.fulfill(sseTurn({ messages }));
			});
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			const input = page.getByRole('textbox', { name: 'Message', exact: true });
			await expect(input).toBeEnabled();
			await page.getByLabel('Choose PDF papers').setInputFiles(
				Array.from({ length: 8 }, (_, index) => ({
					name: `LPBF-study-${index + 1}.pdf`,
					mimeType: 'application/pdf',
					buffer: Buffer.from('%PDF-1.7')
				}))
			);
			await input.fill(
				Array.from(
					{ length: 10 },
					(_, index) => `Compare study ${index + 1} under equivalent heat treatment conditions.`
				).join('\n')
			);
			const send = page.getByRole('button', { name: 'Send', exact: true });
			await expect
				.poll(async () => (await send.boundingBox())!.y + (await send.boundingBox())!.height)
				.toBeLessThanOrEqual(height);
			await expect(send).toBeInViewport({ ratio: 1 });
			await expect
				.poll(async () => {
					const messages = (await page.locator('.message-scroll').boundingBox())!;
					const composer = (await page.locator('.composer').boundingBox())!;
					return messages.y + messages.height - composer.y;
				})
				.toBeLessThanOrEqual(1);
			const context = page.locator('.composer-context');
			await expect(context).toBeVisible();
			await context.evaluate((element) => {
				element.scrollTop = element.scrollHeight;
			});
			await expect(page.getByTestId('pending-source-attachments')).toBeInViewport();
			await expectNoHorizontalOverflow(page);
			if (screenshotDir)
				await page.screenshot({
					path: join(screenshotDir, `research-agent-composed-context-${width}x${height}.png`),
					fullPage: true
				});
			await send.click();
			await expect(page.getByText('Comparison request received.', { exact: true })).toBeVisible();
			expect(sent).toHaveProperty('source_contexts');
			await expect(page.getByTestId('pending-source-context')).toHaveCount(0);
		});
	}

	for (const [path, readyText] of routes) {
		test(`${path} renders usable desktop and mobile viewports`, async ({ page }) => {
			const consoleErrors: string[] = [];
			page.on('console', (message) => {
				if (message.type() === 'error') consoleErrors.push(message.text());
			});
			page.on('pageerror', (error) => consoleErrors.push(error.message));

			await checkViewport(page, path, readyText, { width: 1440, height: 900 });
			await checkViewport(page, path, readyText, { width: 390, height: 844 });

			expect(consoleErrors, `console errors on ${path}`).toEqual([]);
		});
	}

	test('home workspace row More menu stays fully visible', async ({ page }) => {
		await page.setViewportSize({ width: 1440, height: 900 });
		await page.goto('/');

		await page.getByRole('button', { name: 'More actions for 316L LPBF evidence set' }).click();

		const menu = page.locator('.row-menu__panel');
		await expect(menu).toBeVisible();
		await expect(page.getByRole('button', { name: 'Retry processing' })).toBeVisible();
		await expect(page.getByRole('button', { name: 'Export' })).toHaveCount(0);
		await expect(page.getByRole('button', { name: 'Delete' })).toBeVisible();
		expect(await isElementBottomExposed(page, '.row-menu__panel')).toBe(true);

		if (screenshotDir) {
			await page.screenshot({
				path: join(screenshotDir, 'home-row-more-menu-open-desktop.png'),
				fullPage: true
			});
		}
	});

	test('home ready workspace next step opens research objectives', async ({ page }) => {
		await page.setViewportSize({ width: 1440, height: 900 });
		await page.goto('/');

		await expect(page.getByRole('link', { name: 'Enter objectives' })).toHaveAttribute(
			'href',
			`/workspaces/${workspaceId}/objectives`
		);
		await expect(page.getByRole('link', { name: 'Enter comparison' })).toHaveCount(0);
	});

	test('global Research Agent entry asks for a workspace workspace', async ({ page }) => {
		const consoleErrors: string[] = [];
		page.on('console', (message) => {
			if (message.type() === 'error' || message.type() === 'warning') {
				consoleErrors.push(message.text());
			}
		});
		page.on('pageerror', (error) => consoleErrors.push(error.message));

		await page.setViewportSize({ width: 1440, height: 900 });
		await page.goto('/');
		await page.getByRole('button', { name: 'Research Agent' }).click();

		const picker = page.getByRole('dialog', { name: 'Choose a research workspace' });
		await expect(picker).toBeVisible();
		await expect(picker.getByRole('link', { name: /316L LPBF evidence set/ })).toHaveAttribute(
			'href',
			`/workspaces/${workspaceId}/assistant`
		);
		expect(await visibleElementsFitViewport(page, '.workspace-picker')).toBe(true);
		expect(consoleErrors).toEqual([]);

		if (screenshotDir) {
			await page.screenshot({
				path: join(screenshotDir, 'research-agent-workspace-picker-desktop.png'),
				fullPage: true
			});
		}

		await page.setViewportSize({ width: 390, height: 844 });
		expect(await visibleElementsFitViewport(page, '.workspace-picker')).toBe(true);
		if (screenshotDir) {
			await page.screenshot({
				path: join(screenshotDir, 'research-agent-workspace-picker-mobile.png'),
				fullPage: true
			});
		}
	});

	test('research agent completes conversation, capability, draft, and approved write states', async ({
		page
	}) => {
		const consoleErrors: string[] = [];
		const decisions: Array<Record<string, unknown>> = [];
		let trajectory: Array<Record<string, unknown>> = [];
		let pendingApproval: Record<string, unknown> | null = null;
		let messageSequence = 0;

		page.on('console', (message) => {
			if (message.type() === 'error' || message.type() === 'warning') {
				consoleErrors.push(message.text());
			}
		});
		page.on('pageerror', (error) => consoleErrors.push(error.message));

		const handleChatRoute = async (route: Route) => {
			const request = route.request();
			const url = new URL(request.url());
			const path = url.pathname;
			if (path === '/api/v1/conversations' && request.method() === 'POST') {
				return route.fulfill(json(chatSession(), 201));
			}
			if (path === `/api/v1/conversations/${sessionId}` && request.method() === 'GET') {
				const currentTaskId = [...taskFixtures.keys()].at(-1) ?? null;
				return route.fulfill(json({ ...chatSession(), current_task_id: currentTaskId }));
			}
			if (path === `/api/v1/conversations/${sessionId}/messages` && request.method() === 'GET') {
				const currentTaskId = [...taskFixtures.keys()].at(-1) ?? null;
				return route.fulfill(
					json({
						conversation: { ...chatSession(), current_task_id: currentTaskId },
						feedback: [],
						items: trajectory,
						pending_approval: pendingApproval
					})
				);
			}
			if (path === `/api/v1/conversations/${sessionId}/messages` && request.method() === 'POST') {
				const prompt = String(request.postDataJSON().message ?? '');
				messageSequence += 1;
				const turn = agentTurn(prompt, messageSequence);
				trajectory = [...trajectory, ...turn.messages];
				pendingApproval = turn.pending_approval;
				return route.fulfill(sseTurn(turn));
			}
			if (
				/\/tasks\/[^/]+\/operations\/[^/]+\/decision$/.test(path) &&
				request.method() === 'POST'
			) {
				const decision = request.postDataJSON() as Record<string, unknown>;
				const approvedCallId = String(pendingApproval?.tool_call_id ?? '');
				decisions.push(decision);
				pendingApproval = null;
				if (decision.decision === 'rejected') {
					const rejected = agentMessage('msg_result_rejected', 'tool', '', {
						tool_call_id: approvedCallId,
						tool_result: {
							tool_call_id: approvedCallId,
							status: 'failed',
							data: {},
							resource_refs: [],
							warnings: [],
							error_code: 'user_rejected',
							error_message: 'The user rejected this research action.'
						}
					});
					trajectory = [...trajectory, rejected];
					settleTaskFixture(approvedCallId, [rejected]);
					return route.fulfill(
						json({
							status: 'rejected',
							messages: [rejected],
							pending_approval: null,
							error_code: null
						})
					);
				}
				const completed = approvedAgentTurn(approvedCallId);
				trajectory = [...trajectory, ...completed.messages];
				settleTaskFixture(approvedCallId, completed.messages);
				return route.fulfill(json(completed));
			}
			return route.fallback();
		};

		await page.route('**/api/v1/conversations', handleChatRoute);
		await page.route('**/api/v1/conversations/**', handleChatRoute);
		await page.setViewportSize({ width: 1440, height: 900 });
		await page.goto(`/workspaces/${workspaceId}/assistant`);

		await sendAgentMessage(page, 'Hello');
		await expect(page.getByText('Hello. I can help you work with this workspace.')).toBeVisible();
		await expect(page.getByLabel('Research activity')).toHaveCount(0);

		await sendAgentMessage(page, 'Suggest a focused objective');
		await expect(page.getByText('How does energy input affect grain morphology?')).toBeVisible();
		await expect(page.getByText('Proposal context: workspace_supported')).toBeVisible();

		await sendAgentMessage(page, 'Create that objective');
		await expect(page.getByRole('heading', { name: 'Approval required' })).toBeVisible();
		await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeDisabled();
		await page.getByRole('button', { name: 'Reject' }).click();
		await expect(page.getByText('The proposed write was rejected.')).toBeVisible();
		await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();

		await sendAgentMessage(page, 'Create that objective');
		await expect(page.getByRole('heading', { name: 'Approval required' })).toBeVisible();
		await page.setViewportSize({ width: 390, height: 844 });
		await page.reload();
		await expect(page.getByRole('heading', { name: 'Approval required' })).toBeVisible();
		await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeDisabled();
		expect(await visibleElementsFitViewport(page, '.approval')).toBe(true);
		await page.getByRole('button', { name: 'Approve and create' }).click();

		await expect(
			page.getByText('The objective candidate was created for your review.')
		).toBeVisible();
		await expect(page.getByRole('link', { name: 'Open research objective' })).toHaveAttribute(
			'href',
			`/workspaces/${workspaceId}/objectives/obj_agent_1`
		);
		expect(decisions).toEqual([
			expect.objectContaining({ decision: 'rejected', arguments_digest: 'digest_exact_1' }),
			expect.objectContaining({ decision: 'approved', arguments_digest: 'digest_exact_1' })
		]);
		expect(consoleErrors).toEqual([]);
		await expectNoHorizontalOverflow(page);

		if (screenshotDir) {
			await page.screenshot({
				path: join(screenshotDir, 'research-agent-approved-mobile.png'),
				fullPage: true
			});
		}
	});

	test('stored documents keep research routes readable but unavailable for analysis scope', async ({
		page
	}) => {
		const objectiveRequests: string[] = [];
		page.on('request', (request) => {
			const url = new URL(request.url());
			if (url.pathname === `/api/v1/workspaces/${workspaceId}/objectives`) {
				objectiveRequests.push(url.pathname);
			}
		});

		await page.goto(`/workspaces/${workspaceId}/objectives?audit_state=uploaded`);

		await expect(page.getByRole('heading', { name: 'Research objectives' })).toBeVisible();
		await expect(
			page.getByRole('heading', {
				name: 'How does heat treatment affect LPBF 316L tensile strength?'
			})
		).toBeVisible();
		await expect(
			page.getByRole('link', {
				name: 'How does heat treatment affect LPBF 316L tensile strength?'
			})
		).toBeVisible();
		expect(objectiveRequests).toEqual([`/api/v1/workspaces/${workspaceId}/objectives`]);
	});

	test('unprocessed workspaces still allow Research Agent conversation', async ({ page }) => {
		const consoleErrors: string[] = [];
		page.on('console', (message) => {
			if (message.type() === 'error' || message.type() === 'warning') {
				consoleErrors.push(message.text());
			}
		});
		page.on('pageerror', (error) => consoleErrors.push(error.message));

		await page.goto(`/workspaces/${workspaceId}/assistant?audit_state=uploaded`);

		await expect(page.getByRole('heading', { level: 1, name: 'Conversation' })).toBeVisible();
		await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
		await expect(page.getByRole('heading', { name: 'Processing required' })).toHaveCount(0);
		expect(consoleErrors).toEqual([]);
	});

	test('research agent keeps the mobile composer visible across multiple turns', async ({
		page
	}) => {
		const messageRequests: string[] = [];
		let sequence = 0;
		let trajectory: Array<Record<string, unknown>> = [];
		await page.route('**/api/v1/conversations?*', (route) =>
			route.fulfill(
				json({
					items: Array.from({ length: 12 }, (_, index) => ({
						...chatSession(),
						conversation_id: `past_${index}`,
						title: `Prior alloy comparison ${index}`
					})),
					limit: 12,
					offset: 0
				})
			)
		);
		await page.route(`**/api/v1/conversations/${sessionId}/messages`, async (route) => {
			const request = route.request();
			if (request.method() === 'GET')
				return route.fulfill(
					json({
						conversation: {
							...chatSession(),
							current_task_id: latestTaskByConversation.get(sessionId) ?? null
						},
						items: trajectory,
						feedback: [],
						pending_approval: null,
						active_tasks: []
					})
				);
			const prompt = String(request.postDataJSON().message ?? '');
			sequence += 1;
			messageRequests.push(new URL(request.url()).pathname);
			const turn = {
				status: 'completed',
				messages: [
					agentMessage(`msg_mobile_user_${sequence}`, 'user', prompt),
					agentMessage(`msg_mobile_assistant_${sequence}`, 'assistant', `Mobile reply ${sequence}`)
				],
				pending_approval: null,
				error_code: null
			};
			trajectory = [...trajectory, ...turn.messages];
			return route.fulfill(sseTurn(turn));
		});

		await page.setViewportSize({ width: 390, height: 844 });
		await page.addInitScript(() =>
			localStorage.setItem(
				'lens.chatSessionHistory.user_1:col_123',
				JSON.stringify(
					Array.from({ length: 12 }, (_, index) => ({
						conversation_id: `past_${index}`,
						title: `Prior alloy comparison ${index}`,
						created_at: '2026-09-09T08:00:00Z',
						updated_at: '2026-09-09T08:00:00Z'
					}))
				)
			)
		);
		await page.goto(`/workspaces/${workspaceId}/assistant`);

		const composer = page.locator('.composer');
		const input = page.getByRole('textbox', { name: 'Message', exact: true });
		const sendButton = page.getByRole('button', { name: 'Send' });
		await expect(composer).toBeVisible();
		await expect(sendButton).toBeVisible();
		const historyToggle = page.getByRole('button', { name: 'Show history' });
		await expect(historyToggle).toBeVisible();
		await historyToggle.click();
		await expect(page.getByText('Current workspace')).toBeVisible();
		await expect(
			page.getByLabel('Conversation sessions').getByText(workspace().name, { exact: true })
		).toBeVisible();
		await page.getByRole('button', { name: 'Hide history' }).click();
		const mobileLayout = await page.evaluate(() => {
			const inputElement = document.querySelector<HTMLTextAreaElement>('.composer textarea');
			const addButton = document.querySelector<HTMLButtonElement>('.composer .add-papers');
			const buttonElement = document.querySelector<HTMLButtonElement>('.composer .send-message');
			if (!inputElement || !addButton || !buttonElement) return null;
			const inputRect = inputElement.getBoundingClientRect();
			const addRect = addButton.getBoundingClientRect();
			const buttonRect = buttonElement.getBoundingClientRect();
			const brandHex = getComputedStyle(document.documentElement)
				.getPropertyValue('--brand-primary')
				.trim();
			const brandChannels = /^#([\da-f]{2})([\da-f]{2})([\da-f]{2})$/i.exec(brandHex);
			return {
				buttonBottom: buttonRect.bottom,
				addTop: addRect.top,
				inputBottom: inputRect.bottom,
				addCenter: addRect.top + addRect.height / 2,
				inputLeft: inputRect.left,
				buttonColor: getComputedStyle(buttonElement).backgroundColor,
				brandColor: brandChannels
					? `rgb(${Number.parseInt(brandChannels[1], 16)}, ${Number.parseInt(brandChannels[2], 16)}, ${Number.parseInt(brandChannels[3], 16)})`
					: brandHex,
				inputCenter: inputRect.top + inputRect.height / 2,
				buttonCenter: buttonRect.top + buttonRect.height / 2,
				viewportHeight: window.innerHeight
			};
		});
		expect(mobileLayout).not.toBeNull();
		expect(mobileLayout!.buttonBottom).toBeLessThanOrEqual(mobileLayout!.viewportHeight + 1);
		expect(mobileLayout!.addTop).toBeGreaterThanOrEqual(mobileLayout!.inputBottom);
		expect(Math.abs(mobileLayout!.addCenter - mobileLayout!.buttonCenter)).toBeLessThan(4);
		expect(mobileLayout!.buttonColor).not.toBe('rgba(0, 0, 0, 0)');

		await input.fill('First question');
		await input.press('Shift+Enter');
		await input.press('Shift+Enter');
		await expect(input).toHaveValue('First question\n\n');
		expect(
			await input.evaluate((element) => element.getBoundingClientRect().height)
		).toBeGreaterThan(60);
		await input.dispatchEvent('keydown', { key: 'Enter', isComposing: true });
		await input.dispatchEvent('keydown', { key: 'Enter', keyCode: 229 });
		expect(messageRequests).toHaveLength(0);
		await input.press('Enter');
		await expect(page.getByText('Mobile reply 1')).toBeVisible();
		await input.fill('Follow-up question');
		await sendButton.click();
		await expect(page.getByText('Mobile reply 2')).toBeVisible();
		expect(messageRequests).toEqual([
			`/api/v1/conversations/${sessionId}/messages`,
			`/api/v1/conversations/${sessionId}/messages`
		]);

		await page.setViewportSize({ width: 390, height: 520 });
		await page.getByRole('button', { name: 'Show history' }).click();
		await expect(page.locator('.history-select')).toHaveCount(13);
		await expect(sendButton).toBeInViewport();
		await page.getByRole('button', { name: 'Hide history' }).click();
		await input.focus();
		await expect(sendButton).toBeInViewport();

		await page.setViewportSize({ width: 320, height: 568 });
		await expect(sendButton).toBeInViewport();
		await expectNoHorizontalOverflow(page);
	});

	for (const width of [1440, 390]) {
		test(`research agent preserves long conversation reading at ${width}px`, async ({ page }) => {
			await page.setViewportSize({ width, height: 844 });
			await page.addInitScript(() =>
				localStorage.setItem('lens.chatSession.user_1:col_123', 'chat_1')
			);
			let history = Array.from({ length: 60 }, (_, index) =>
				agentMessage(
					`history_${index}`,
					index % 2 ? 'assistant' : 'user',
					index % 2
						? `Study ${index}: The reported grain size must be compared under the same heat treatment and measurement conditions.`
						: `Compare the LPBF process conditions in study ${index}.`
				)
			);
			let finish!: () => void;
			const pending = new Promise<void>((resolve) => {
				finish = resolve;
			});
			await page.route(`**/api/v1/conversations/${sessionId}/messages`, async (route) => {
				const request = route.request();
				if (request.method() === 'GET')
					return route.fulfill(
						json({
							conversation: {
								...chatSession(),
								current_task_id: latestTaskByConversation.get(sessionId) ?? null
							},
							items: history,
							feedback: [],
							pending_approval: null,
							active_tasks: []
						})
					);
				await pending;
				const turn = {
					status: 'completed',
					completion_reason: 'model_answer',
					warnings: [],
					messages: [
						agentMessage('new_user', 'user', 'Compare the remaining studies'),
						agentMessage('new_tool_request', 'assistant', '', {
							tool_calls: [
								{
									tool_call_id: 'inspect_1',
									name: 'get_workspace_context',
									arguments: {},
									position: 0
								}
							]
						}),
						agentMessage('new_tool_result', 'tool', '', {
							tool_call_id: 'inspect_1',
							tool_result: {
								tool_call_id: 'inspect_1',
								status: 'succeeded',
								data: { workspace: { paper_count: 30 } },
								resource_refs: [],
								warnings: [],
								error_code: null,
								error_message: null
							}
						}),
						agentMessage(
							'new_answer',
							'assistant',
							'The remaining studies require matching heat treatments before comparing grain size.'
						)
					]
				};
				history = [...history, ...turn.messages];
				return route.fulfill(sseTurn(turn));
			});
			try {
				await page.goto(`/workspaces/${workspaceId}/assistant`);
				await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
				await expect(page.getByTestId('user-message')).toHaveCount(10);
				await expect(
					page.getByText(history[59].content as string, { exact: true })
				).toBeInViewport();
				const earlier = page.getByRole('button', { name: 'Earlier messages' });
				await earlier.scrollIntoViewIfNeeded();
				const anchor = page.getByText(history[40].content as string, { exact: true });
				const before = (await anchor.boundingBox())!.y;
				await earlier.click();
				await expect(page.getByTestId('user-message')).toHaveCount(20);
				await expect
					.poll(async () => Math.abs((await anchor.boundingBox())!.y - before))
					.toBeLessThan(3);
				await sendAgentMessage(page, 'Compare the remaining studies');
				await expect(page.getByTestId('research-progress')).toBeInViewport();
				const scroll = page.locator('.message-scroll');
				await scroll.hover();
				await page.mouse.wheel(0, -100000);
				await expect.poll(() => scroll.evaluate((element) => element.scrollTop)).toBeLessThan(2);
				await expect(page.getByRole('button', { name: 'Latest message' })).toBeVisible();
				const firstVisibleUser = await page.getByTestId('user-message').first().textContent();
				finish();
				await expect(page.getByTestId('research-progress')).toHaveCount(0);
				await expect(page.getByTestId('user-message').first()).toHaveText(firstVisibleUser!);
				await expect.poll(() => scroll.evaluate((element) => element.scrollTop)).toBeLessThan(2);
				await page.getByRole('button', { name: 'Latest message' }).click();
				await expect(
					page.getByText(
						'The remaining studies require matching heat treatments before comparing grain size.',
						{ exact: true }
					)
				).toBeInViewport();
				await expectNoHorizontalOverflow(page);
				if (screenshotDir)
					await page.screenshot({
						path: join(screenshotDir, `research-agent-long-conversation-${width}.png`),
						fullPage: true
					});
			} finally {
				finish();
			}
		});
	}

	test('anchors live research progress to the assistant response', async ({ page }) => {
		let completeTurn!: () => void;
		let completedMessages: Array<Record<string, unknown>> = [];
		const turnCompletion = new Promise<void>((resolve) => {
			completeTurn = resolve;
		});
		await page.route(`**/api/v1/conversations/${sessionId}/messages`, async (route) => {
			const turn = {
				status: 'completed',
				completion_reason: 'model_answer',
				warnings: [],
				messages: [
					agentMessage('msg_progress_user', 'user', 'Track this'),
					agentMessage('msg_progress_assistant', 'assistant', 'Research complete')
				],
				pending_approval: null,
				error_code: null
			};
			if (route.request().method() === 'POST') {
				await turnCompletion;
				completedMessages = turn.messages;
				return route.fulfill(sseTurn(turn));
			}
			return route.fulfill(
				json({
					conversation: {
						...chatSession(),
						current_task_id: latestTaskByConversation.get(sessionId) ?? null
					},
					items: completedMessages,
					feedback: [],
					pending_approval: null,
					active_tasks: []
				})
			);
		});

		try {
			await page.goto(`/workspaces/${workspaceId}/assistant`);
			await expect(page.getByRole('textbox', { name: 'Message', exact: true })).toBeEnabled();
			await expect(page.locator('.conversation-header')).toHaveCount(0);
			await sendAgentMessage(page, 'Track this');
			await expect(page.getByTestId('research-progress')).toHaveCount(1);
			await expect(page.locator('.assistant-message .assistant-progress')).toBeVisible();
			await expect(page.locator('.conversation-header')).not.toContainText(/Ready|Working/);
			await expect(page.locator('.conversation > .status-progress')).toHaveCount(0);
			if (screenshotDir) {
				await page.screenshot({
					path: join(screenshotDir, 'research-agent-inline-progress-desktop.png'),
					fullPage: true,
					animations: 'disabled'
				});
			}

			await page.setViewportSize({ width: 390, height: 844 });
			await expect(page.locator('.assistant-message .assistant-progress')).toBeVisible();
			await expect(page.locator('.conversation-header')).not.toContainText(/Ready|Working/);
			if (screenshotDir) {
				await page.screenshot({
					path: join(screenshotDir, 'research-agent-inline-progress-mobile.png'),
					fullPage: true,
					animations: 'disabled'
				});
			}
		} finally {
			completeTurn();
		}

		await expect(page.getByText('Research complete', { exact: true })).toBeVisible();
		await expect(page.getByTestId('research-progress')).toHaveCount(0);
		await expect(page.locator('.conversation-header')).not.toContainText(/Ready|Working/);
	});

	test('mobile app chrome keeps controls inside the viewport', async ({ page }) => {
		await page.setViewportSize({ width: 390, height: 844 });
		await page.goto('/');

		await expect(page.getByRole('banner')).toBeVisible();
		expect(await visibleElementsFitViewport(page, 'header.site-header')).toBe(true);
		await expect(page.getByRole('textbox', { name: 'Global search', exact: true })).toHaveCount(0);
		expect(await visibleElementsFitViewport(page, '.header-actions')).toBe(true);
		expect(await visibleElementsFitViewport(page, '.header-actions button')).toBe(true);
	});

	test('language preference updates document language and restores focus', async ({ page }) => {
		await page.goto('/');
		await expect(page.locator('.workspaces-table')).toContainText('316L LPBF evidence set');
		await page.getByRole('button', { name: /^Account menu:/ }).click();
		await page.getByRole('button', { name: /^Language / }).click();
		await page.getByRole('button', { name: '简体中文', exact: true }).click();
		await expect(page.locator('html')).toHaveAttribute('lang', 'zh-CN');
		const language = page.getByRole('button', { name: /^语言 / });
		await expect(language).toBeFocused();
		await language.click();
		await expect(page.getByRole('button', { name: '简体中文', exact: true })).toHaveAttribute(
			'aria-pressed',
			'true'
		);
		await page.getByRole('button', { name: 'English', exact: true }).click();
		await expect(page.locator('html')).toHaveAttribute('lang', 'en');
		await expect(page.getByRole('button', { name: /^Language / })).toBeFocused();
	});

	test('create workspace keeps the background inert and restores focus', async ({ page }) => {
		await page.goto('/');
		await expect(page.locator('.workspaces-table')).toContainText('316L LPBF evidence set');
		const trigger = page.getByRole('button', { name: 'Create workspace', exact: true });
		await trigger.click();
		const dialog = page.getByRole('dialog', { name: 'Create workspace', exact: true });
		await expect(dialog).toBeVisible();
		await expect(dialog.getByLabel('Workspace name', { exact: true })).toBeFocused();
		await trigger.focus();
		await expect(dialog.getByLabel('Workspace name', { exact: true })).toBeFocused();
		await page.keyboard.press('Tab');
		await expect(dialog.locator('textarea')).toBeFocused();
		await page.keyboard.press('Tab');
		await expect(dialog.getByRole('button', { name: 'Cancel', exact: true })).toBeFocused();
		await page.keyboard.press('Tab');
		await expect(dialog.getByRole('button', { name: 'Create', exact: true })).toBeFocused();
		await page.keyboard.press('Escape');
		await expect(dialog).not.toBeVisible();
		await expect(trigger).toBeFocused();
	});

	test('narrow workspace cards keep their actions reachable', async ({ page }) => {
		await page.setViewportSize({ width: 320, height: 844 });
		await page.goto('/');
		await expect(page.locator('.workspace-list-card').first()).toBeVisible();
		expect(await visibleElementsFitViewport(page, '.workspace-list-card')).toBe(true);
		expect(await visibleElementsFitViewport(page, '.workspace-list-card__actions a')).toBe(true);
	});

	test('workspace navigation identifies the active route and exposes secondary destinations', async ({
		page
	}) => {
		await page.goto(`/workspaces/${workspaceId}/objectives`);
		await expect(
			page.getByRole('heading', {
				name: 'How does heat treatment affect LPBF 316L tensile strength?'
			})
		).toBeVisible();
		const nav = page.getByRole('navigation', { name: 'Workspace navigation', exact: true });
		await expect(nav.getByRole('link', { name: 'Objectives', exact: true })).toHaveAttribute(
			'aria-current',
			'page'
		);
		await expect(nav.getByRole('link', { name: 'Papers', exact: true })).toBeVisible();
		await expect(nav.getByRole('link', { name: 'AI Copilot', exact: true })).toBeVisible();
	});

	test('mobile document reader exposes Source modes without clipping', async ({ page }) => {
		await page.setViewportSize({ width: 390, height: 844 });
		await page.goto(`/workspaces/${workspaceId}/documents/${documentId}?view=parsed-paper`);

		await expect(page.getByText('Paper A').first()).toBeVisible();
		expect(await visibleElementsFitViewport(page, '.reader-header')).toBe(true);
		expect(await visibleElementsFitViewport(page, '.reader-mode-tabs')).toBe(true);
		await expect(page.getByRole('tab', { name: 'Parsed Paper' })).toBeVisible();
		await expect(page.getByRole('tab', { name: 'PDF Preview' })).toBeVisible();
	});

	test('shows aggregate preparation progress for active paper runs', async ({ page }) => {
		await page.setViewportSize({ width: 1440, height: 900 });
		await page.goto(`/workspaces/${workspaceId}?audit_state=processing`);

		await expect(
			page.getByRole('progressbar', { name: 'Paper preparation progress' })
		).toHaveAttribute('aria-valuenow', '70');
		await expect(page.locator('.active-progress__meta')).toContainText('0 / 2 papers ready');
		await expect(page.locator('.active-progress__meta')).toContainText('2 processing');
		if (screenshotDir) {
			await page.screenshot({
				path: join(screenshotDir, 'workspace-preparation-progress-desktop.png'),
				fullPage: true
			});
		}

		await page.setViewportSize({ width: 390, height: 844 });
		await expect(
			page.getByRole('progressbar', { name: 'Paper preparation progress' })
		).toBeVisible();
		if (screenshotDir) {
			await page.screenshot({
				path: join(screenshotDir, 'workspace-preparation-progress-mobile.png'),
				fullPage: true
			});
		}
	});
});

async function isElementBottomExposed(page: Page, selector: string) {
	return page.evaluate((targetSelector) => {
		const target = document.querySelector(targetSelector);
		if (!(target instanceof HTMLElement)) return false;
		const rect = target.getBoundingClientRect();
		const x = rect.left + rect.width / 2;
		const y = rect.bottom - Math.min(12, rect.height / 3);
		const hit = document.elementFromPoint(x, y);
		return Boolean(hit && target.contains(hit));
	}, selector);
}

async function visibleElementsFitViewport(page: Page, selector: string) {
	return page.evaluate((targetSelector) => {
		const viewportWidth = window.innerWidth;
		return Array.from(document.querySelectorAll<HTMLElement>(targetSelector))
			.filter((element) => {
				const rect = element.getBoundingClientRect();
				const style = getComputedStyle(element);
				return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden';
			})
			.every((element) => {
				const rect = element.getBoundingClientRect();
				return rect.left >= -1 && rect.right <= viewportWidth + 1;
			});
	}, selector);
}

async function checkViewport(
	page: Page,
	path: string,
	readyText: string,
	viewport: { width: number; height: number }
) {
	await page.setViewportSize(viewport);
	await page.goto(path);
	const heading = page.getByRole('heading', { name: readyText }).first();
	if ((await heading.count()) > 0) {
		await expect(heading).toBeVisible();
	} else {
		await expect(page.getByText(readyText).first()).toBeVisible();
	}
	await waitForVisualReady(page);
	await expectVisibleInteractionsHaveNames(page);
	await expectNoHorizontalOverflow(page);
	if (screenshotDir) {
		await page.screenshot({
			path: join(screenshotDir, `${routeScreenshotName(path)}-${viewport.width}.png`),
			fullPage: true
		});
	}
}

async function waitForVisualReady(page: Page) {
	await page.waitForLoadState('networkidle');
}

function routeScreenshotName(path: string) {
	return path
		.replace(/^\//, 'root/')
		.replace(/[^a-z0-9]+/gi, '-')
		.replace(/^-|-$/g, '')
		.toLowerCase();
}

async function expectNoHorizontalOverflow(page: Page) {
	const overflow = await page.evaluate(() => {
		const root = document.querySelector('.document-workbench-root');
		const rootWidth = root instanceof HTMLElement ? root.scrollWidth : 0;
		const width = Math.max(
			document.documentElement.scrollWidth,
			document.body.scrollWidth,
			rootWidth
		);
		return { width, innerWidth: window.innerWidth, overflowing: width > window.innerWidth + 1 };
	});
	expect(overflow.overflowing, `page width ${overflow.width} exceeds ${overflow.innerWidth}`).toBe(
		false
	);
}

async function expectVisibleInteractionsHaveNames(page: Page) {
	const unnamed = await page.evaluate(() => {
		const selector = [
			'a[href]',
			'button:not([disabled])',
			'input:not([disabled])',
			'select:not([disabled])',
			'textarea:not([disabled])',
			'summary'
		].join(',');
		return Array.from(document.querySelectorAll<HTMLElement>(selector))
			.filter((element) => {
				const rect = element.getBoundingClientRect();
				const style = window.getComputedStyle(element);
				return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden';
			})
			.filter((element) => {
				const id = element.id;
				const labelledBy = element.getAttribute('aria-labelledby');
				const label =
					(id && document.querySelector(`label[for="${CSS.escape(id)}"]`)?.textContent?.trim()) ||
					element.closest('label')?.textContent?.trim() ||
					(labelledBy && document.getElementById(labelledBy)?.textContent?.trim()) ||
					element.getAttribute('aria-label')?.trim() ||
					element.getAttribute('title')?.trim() ||
					element.getAttribute('placeholder')?.trim() ||
					element.textContent?.trim();
				return !label;
			})
			.map((element) => element.outerHTML.slice(0, 160));
	});
	expect(unnamed).toEqual([]);
}

async function mockMessageBranches(
	page: Page,
	options: {
		unanswered?: boolean;
		failCreateOnce?: boolean;
		condition?: 'running' | 'approval';
		checkpoint?: boolean;
	} = {}
) {
	const question = 'Compare the tensile strengths reported for these LPBF specimens.';
	const source = {
		resource_ref: {
			resource_type: 'source',
			resource_id: 'doc_1:methods',
			href: `/workspaces/${workspaceId}/documents/${documentId}?source_ref=methods`
		},
		workspace_id: workspaceId,
		document_id: documentId,
		document_title: 'LPBF tensile study',
		source_kind: 'text_window',
		source_ref: 'methods',
		page: 3,
		quote: 'The specimens were tensile tested at 293 K.',
		heading_path: 'Methods',
		quote_truncated: false
	};
	const original = [
		agentMessage('question', 'user', question, { source_contexts: [source] }),
		...(options.unanswered ? [] : [agentMessage('answer', 'assistant', 'Original comparison')]),
		...(options.checkpoint
			? [
					agentMessage('later', 'user', 'What about specimen orientation?'),
					agentMessage('later-answer', 'assistant', 'Check specimen orientation separately.')
				]
			: [])
	];
	const base = {
		conversation_id: sessionId,
		user_id: 'user_1',
		workspace_id: workspaceId,
		created_at: now(),
		updated_at: now()
	};
	const sessions = new Map<string, Record<string, unknown>>([[sessionId, base]]);
	const trajectories = new Map<string, ReturnType<typeof agentMessage>[]>([[sessionId, original]]);
	const requestIds: string[] = [];
	const branchModes: string[] = [];
	const branchParents = new Map<string, string | null>();
	const requests = new Map<string, string>();
	const sent: Record<string, unknown>[] = [];
	let successfulRevisionCount = 0;
	const activeTips = new Map<string, string>();
	const currentPaths = new Map<string, ReturnType<typeof agentMessage>[]>([[sessionId, original]]);
	if (options.condition) {
		const initialTaskId = `fixture-task-${++taskSequence}`;
		const pendingApproval =
			options.condition === 'approval'
				? {
						operation_id: 'op_pending',
						task_id: initialTaskId,
						tool_call_id: 'pending',
						assistant_message_id: 'request',
						position: 0,
						name: 'create_objective_candidate',
						arguments: { question: 'Compare tensile conditions' },
						arguments_digest: 'a'.repeat(64),
						status: 'approval_required',
						started_at: null,
						finished_at: null,
						error_code: null,
						decision_user_id: null,
						decision_arguments_digest: null,
						decided_at: null
					}
				: null;
		registerTaskFixture(
			initialTaskId,
			'question',
			{
				messages: original,
				status: options.condition === 'running' ? 'running' : 'approval_required',
				pending_approval: pendingApproval,
				checkpoint_revision: 1
			},
			sessionId
		);
	}

	await page.addInitScript(() => {
		localStorage.setItem('lens.chatSession.user_1:col_123:documents', 'chat_1');
		localStorage.setItem(
			'lens.chatSession.user_1:col_123',
			localStorage.getItem('lens.chatSession.user_1:col_123') || 'chat_1'
		);
	});
	await page.route('**/api/v1/conversations**', async (route) => {
		const path = new URL(route.request().url()).pathname;
		const method = route.request().method();
		const parts = path.split('/');
		const id = parts[4] || sessionId;
		const taskList = path.match(/^\/api\/v1\/conversations\/([^/]+)\/tasks$/);
		if (taskList && method === 'GET') {
			const items = [...taskFixtures.entries()]
				.filter(([taskId]) => taskOwners.get(taskId) === taskList[1])
				.map(([taskId, fixture]) => taskDetailPayload(taskId, fixture));
			return route.fulfill(json({ items, limit: 100, offset: 0 }));
		}
		const taskEvents = path.match(/^\/api\/v1\/conversations\/([^/]+)\/tasks\/([^/]+)\/events$/);
		if (taskEvents) {
			const fixture = taskFixtures.get(taskEvents[2]);
			const detail = taskDetailPayload(taskEvents[2], fixture);
			return route.fulfill({
				status: 200,
				contentType: 'text/event-stream',
				body: `event: task.snapshot\ndata: ${JSON.stringify({
					task_id: taskEvents[2],
					status: detail.status,
					checkpoint_revision: detail.checkpoint_revision,
					message_id: fixture?.turn.message_id ?? detail.final_message_id,
					text: fixture?.turn.content ?? ''
				})}\n\n`
			});
		}
		const taskTranscript = path.match(
			/^\/api\/v1\/conversations\/([^/]+)\/tasks\/([^/]+)\/transcript$/
		);
		if (taskTranscript)
			return route.fulfill(
				json(taskTranscriptPayload(taskTranscript[2], taskFixtures.get(taskTranscript[2])))
			);
		const taskDetail = path.match(/^\/api\/v1\/conversations\/([^/]+)\/tasks\/([^/]+)$/);
		if (taskDetail) {
			const fixture = taskFixtures.get(taskDetail[2]);
			return route.fulfill(json(taskDetailPayload(taskDetail[2], fixture)));
		}
		if (path === `/api/v1/conversations/${id}` && method === 'GET')
			return route.fulfill(
				json({ ...sessions.get(id), current_task_id: latestTaskByConversation.get(id) ?? null })
			);
		if (!parts[4]) {
			if (method === 'POST') return route.fulfill(json(base, 201));
			return route.fulfill(json({ items: [...sessions.values()], limit: 12, offset: 0 }));
		}
		if (parts[5] === 'tree') {
			const nodes = [...trajectories.entries()].flatMap(([owner, items]) =>
				items.flatMap((message, index) => {
					if (message.role !== 'user') return [];
					const parentMessageId =
						branchParents.get(message.message_id) ??
						items
							.slice(0, index)
							.reverse()
							.find((candidate) => candidate.role === 'user')?.message_id;
					return [
						{
							node_id: `message:${message.message_id}`,
							kind: 'message',
							parent_node_id: parentMessageId
								? `message:${parentMessageId}`
								: `conversation:${owner}`,
							edge_kind: parentMessageId ? 'parent' : 'conversation',
							conversation_id: owner,
							message_id: message.message_id,
							task_id: null,
							preview: message.content,
							forked_from_message_id: null,
							deleted_source: false
						}
					];
				})
			);
			if (options.condition) {
				const taskId = latestTaskByConversation.get(id);
				if (taskId) {
					const fixture = taskFixtures.get(taskId);
					nodes.push({
						node_id: `task:${taskId}`,
						kind: 'task',
						parent_node_id: 'message:question',
						edge_kind: 'task',
						conversation_id: id,
						message_id: null,
						task_id: taskId,
						preview: options.condition === 'running' ? 'Working' : 'Awaiting approval',
						forked_from_message_id: null,
						deleted_source: false,
						status: taskStatus(fixture)
					});
				}
			}
			return route.fulfill(
				json({
					root_conversation_id: sessionId,
					active_path: options.condition
						? [
								`conversation:${sessionId}`,
								'message:question',
								`task:${latestTaskByConversation.get(id)}`
							]
						: trajectories
								.get(id)!
								.filter((item) => item.role === 'user')
								.map((item) => `message:${item.message_id}`),
					nodes
				})
			);
		}
		if (parts[5] === 'active-path' && method === 'PUT') {
			const body = route.request().postDataJSON() as Record<string, unknown>;
			if (typeof body.tip_message_id === 'string') {
				activeTips.set(id, body.tip_message_id);
				const allMessages = trajectories.get(id)!;
				const index = allMessages.findIndex((item) => item.message_id === body.tip_message_id);
				currentPaths.set(id, allMessages.slice(0, Math.max(1, index + 2)));
			}
			return route.fulfill(json({ ...sessions.get(id), current_task_id: null }));
		}

		const action = path.match(
			/^\/api\/v1\/conversations\/([^/]+)\/messages\/([^/]+)\/(edits|regenerations)$/
		);
		if (action && method === 'POST') {
			const body = route.request().postDataJSON() as Record<string, unknown>;
			const mode = action[3] === 'edits' ? 'revise' : 'continue';
			requestIds.push(String(body.request_id));
			branchModes.push(mode);
			if (options.failCreateOnce && requestIds.length === 1) return route.abort('failed');
			const originalMessage = trajectories
				.get(id)!
				.find((message) => message.message_id === action[2]);
			const content =
				mode === 'revise' ? String(body.message ?? '') : (originalMessage?.content ?? question);
			const revisionNumber = ++successfulRevisionCount;
			const triggerMessageId = mode === 'revise' ? `branch_${revisionNumber}-question` : action[2];
			const messages = [
				agentMessage(triggerMessageId, 'user', content, {
					conversation_id: id,
					source_contexts:
						mode === 'revise'
							? (body.source_contexts ?? [source])
							: (originalMessage?.source_contexts ?? [source])
				}),
				agentMessage(
					`${id}-answer-${revisionNumber}`,
					'assistant',
					`Revised comparison ${revisionNumber}`,
					{ conversation_id: id }
				)
			];
			sent.push({
				...body,
				message: content,
				branch_revision: mode === 'revise',
				source_contexts:
					mode === 'revise'
						? (body.source_contexts ?? [source])
						: (originalMessage?.source_contexts ?? [source])
			});
			trajectories.set(id, messages);
			currentPaths.set(id, messages);
			const requestId = String(body.request_id);
			const taskId = requests.get(requestId) ?? `fixture-task-${++taskSequence}`;
			requests.set(requestId, taskId);
			return route.fulfill(
				acceptedTask(taskId, triggerMessageId, {
					messages,
					status: 'completed',
					pending_approval: null,
					checkpoint_revision: 1
				})
			);
		}
		if (parts[5] === 'messages') {
			if (method === 'POST') {
				const body = route.request().postDataJSON() as Record<string, unknown>;
				const existing = trajectories.get(id)!;
				const selectedTip = activeTips.get(id);
				const triggerMessageId =
					selectedTip === 'question' || body.parent_message_id === 'question'
						? `branch_${sent.length + 1}-question`
						: `message-${sent.length + 1}-question`;
				const parentTip = activeTips.get(id);
				if (parentTip) branchParents.set(triggerMessageId, parentTip);
				const messages = [
					agentMessage(triggerMessageId, 'user', String(body.message ?? ''), {
						conversation_id: id,
						source_contexts: body.source_contexts ?? []
					}),
					agentMessage(
						`${id}-answer-${sent.length + 1}`,
						'assistant',
						`Revised comparison ${sent.length + 1}`,
						{ conversation_id: id }
					)
				];
				sent.push(body);
				activeTips.delete(id);
				currentPaths.set(id, [...(currentPaths.get(id) ?? existing), ...messages]);
				trajectories.set(id, [...existing, ...messages]);
				return route.fulfill(
					acceptedTask(`fixture-task-${++taskSequence}`, triggerMessageId, {
						messages,
						status: 'completed',
						pending_approval: null,
						checkpoint_revision: 1
					})
				);
			}
			const taskId = latestTaskByConversation.get(id) ?? null;
			const fixture = taskId ? taskFixtures.get(taskId) : undefined;
			const allMessages = trajectories.get(id)!;
			const tip = activeTips.get(id);
			const historicalSelection = tip === 'question';
			const messages = historicalSelection
				? [
						allMessages.find((item) => item.message_id === 'question') ?? allMessages[0],
						agentMessage('historical-answer', 'assistant', 'Historical checkpoint', {
							conversation_id: id
						})
					]
				: tip
					? allMessages.slice(
							0,
							Math.max(1, allMessages.findIndex((item) => item.message_id === tip) + 1)
						)
					: (currentPaths.get(id) ?? allMessages);
			return route.fulfill(
				json({
					conversation: { ...sessions.get(id), current_task_id: taskId },
					tip_message_id: messages.at(-1)?.message_id ?? null,
					items: messages,
					feedback: [],
					active_tasks:
						fixture &&
						['accepted', 'running', 'approval_required', 'interrupted'].includes(
							taskStatus(fixture)
						)
							? [
									{
										task_id: taskId,
										status: taskStatus(fixture),
										checkpoint_revision: fixture.turn.checkpoint_revision ?? 1,
										active_operation: fixture.turn.pending_approval ?? null
									}
								]
							: []
				})
			);
		}
		return route.fulfill(json(sessions.get(id) ?? base));
	});
	return { question, original, source, sent, requestIds, branchModes };
}

async function mockApis(page: Page) {
	await page.route('**/*', async (route) => {
		const url = new URL(route.request().url());
		const path = url.pathname;
		const method = route.request().method();
		const referer = route.request().headers().referer;
		const auditState = readAuditState(url, referer);

		if (!path.startsWith('/api/v1/') && !path.startsWith('/user-api/v1/')) return route.continue();

		if (path === '/user-api/v1/me/permissions') {
			return route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({ permission_codes: [] })
			});
		}
		if (path === '/user-api/v1/me') {
			return route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify(authPayload())
			});
		}
		if (path === '/api/v1/model-connections') {
			return route.fulfill(
				json({ items: [{ connection_id: 'lab-a', display_name: 'Lab A', model: 'model-a' }] })
			);
		}
		if (path === '/api/v1/workspaces') {
			if (method === 'POST') return route.fulfill(json(workspace(auditState)));
			return route.fulfill(json({ items: [workspace(auditState)] }));
		}
		if (path === `/api/v1/workspaces/${workspaceId}`)
			return route.fulfill(json(workspace(auditState)));
		if (path === `/api/v1/workspaces/${workspaceId}/documents`) {
			return route.fulfill(
				json(
					auditState === 'processing'
						? { count: 2, items: [uploadedFile(auditState), processingDocument()] }
						: { count: 1, items: [uploadedFile(auditState)] }
				)
			);
		}
		if (path === `/api/v1/workspaces/${workspaceId}/documents/doc_1/preparation`)
			return route.fulfill(
				json({
					...preparationState(),
					document_id: documentId,
					status: 'completed',
					current_stage: 'completed',
					progress_percent: 100,
					preparation_fingerprint: 'fingerprint-doc-1'
				})
			);
		if (path === `/api/v1/workspaces/${workspaceId}/documents/doc_2/preparation`) {
			return route.fulfill(json(preparationState()));
		}
		if (path === `/api/v1/workspaces/${workspaceId}/documents/profiles`)
			return route.fulfill(json(documentProfiles()));
		if (path === `/api/v1/workspaces/${workspaceId}/documents/${documentId}/profile`) {
			return route.fulfill(json(documentProfile()));
		}
		if (path === `/api/v1/workspaces/${workspaceId}/documents/${documentId}/content`) {
			return route.fulfill(json(documentContent()));
		}
		if (path === `/api/v1/workspaces/${workspaceId}/documents/${documentId}/markdown`) {
			return route.fulfill(json(documentMarkdown()));
		}
		if (path === `/api/v1/workspaces/${workspaceId}/documents/${documentId}/source`) {
			return route.fulfill({ status: 204, body: '' });
		}
		if (path === `/api/v1/workspaces/${workspaceId}/objectives`) {
			return route.fulfill(json(objectives(auditState)));
		}
		if (path === `/api/v1/workspaces/${workspaceId}/objectives/${objectiveId}`) {
			return route.fulfill(json(objectiveDetail()));
		}
		if (
			path === `/api/v1/workspaces/${workspaceId}/objectives/${objectiveId}/experiment-analysis`
		) {
			return route.fulfill(
				json({
					workspace_id: workspaceId,
					objective_id: objectiveId,
					projection_version: 'paper-experiment-analysis.v1',
					analysis_version: 1,
					selections: [],
					comparison_groups: [],
					experiments: [],
					findings: [objectiveFinding()]
				})
			);
		}
		if (path === '/api/v1/conversations' && method === 'GET')
			return route.fulfill(json({ items: [chatSession()], limit: 12, offset: 0 }));
		if (path === '/api/v1/conversations' && method === 'POST')
			return route.fulfill(json(chatSession(), 201));
		if (path === `/api/v1/conversations/${sessionId}` && method === 'GET') {
			const taskId = latestTaskByConversation.get(sessionId) ?? null;
			return route.fulfill(json({ ...chatSession(), current_task_id: taskId }));
		}
		const scopedTaskList = path.match(/^\/api\/v1\/conversations\/([^/]+)\/tasks$/);
		if (scopedTaskList && method === 'GET') {
			const items = [...taskFixtures.entries()]
				.filter(([taskId]) => taskOwners.get(taskId) === scopedTaskList[1])
				.map(([taskId, fixture]) => taskDetailPayload(taskId, fixture));
			return route.fulfill(json({ items, limit: 100, offset: 0 }));
		}
		const scopedTaskEvents = path.match(
			/^\/api\/v1\/conversations\/([^/]+)\/tasks\/([^/]+)\/events$/
		);
		if (scopedTaskEvents) {
			const fixture = taskFixtures.get(scopedTaskEvents[2]);
			const detail = taskDetailPayload(scopedTaskEvents[2], fixture);
			return route.fulfill({
				status: 200,
				contentType: 'text/event-stream',
				body: `event: task.snapshot\ndata: ${JSON.stringify({
					task_id: scopedTaskEvents[2],
					status: detail.status,
					checkpoint_revision: detail.checkpoint_revision,
					message_id: fixture?.turn.message_id ?? detail.final_message_id,
					text: fixture?.turn.content ?? ''
				})}\n\n`
			});
		}
		const scopedTranscript = path.match(
			/^\/api\/v1\/conversations\/([^/]+)\/tasks\/([^/]+)\/transcript$/
		);
		if (scopedTranscript)
			return route.fulfill(
				json(taskTranscriptPayload(scopedTranscript[2], taskFixtures.get(scopedTranscript[2])))
			);
		const scopedTaskDetail = path.match(/^\/api\/v1\/conversations\/([^/]+)\/tasks\/([^/]+)$/);
		if (scopedTaskDetail) {
			const fixture = taskFixtures.get(scopedTaskDetail[2]);
			return route.fulfill(json(taskDetailPayload(scopedTaskDetail[2], fixture)));
		}
		if (path === `/api/v1/conversations/${sessionId}/messages`) {
			const taskId = [...taskFixtures.entries()].at(-1)?.[0] ?? null;
			const fixture = taskId ? taskFixtures.get(taskId) : undefined;
			return route.fulfill(
				json({
					conversation: { ...chatSession(), current_task_id: taskId },
					items: fixture?.turn.messages ?? [],
					feedback: [],
					pending_approval: fixture?.turn.pending_approval ?? null
				})
			);
		}

		return route.fulfill(json({ detail: `unhandled audit route: ${path}` }, 404));
	});
}

function json(body: unknown, status = 200) {
	return {
		status,
		contentType: 'application/json',
		body: JSON.stringify({
			code: status >= 400 ? 200205 : 200,
			message: status >= 400 ? 'Unavailable' : 'success',
			data: body ?? {},
			meta: null
		})
	};
}

function taskStatus(fixture: { turn: TaskFixtureTurn } | undefined) {
	return (
		fixture?.turn.status ?? (fixture?.turn.pending_approval ? 'approval_required' : 'completed')
	);
}

function taskDetailPayload(
	taskId: string,
	fixture:
		| { triggerMessageId: string; turn: TaskFixtureTurn; finalMessageId: string | null }
		| undefined
) {
	const status = taskStatus(fixture);
	return {
		task_id: taskId,
		conversation_id: taskOwners.get(taskId) ?? sessionId,
		trigger_message_id: fixture?.triggerMessageId ?? null,
		final_message_id: fixture?.finalMessageId ?? null,
		checkpoint_revision: fixture?.turn.checkpoint_revision ?? 1,
		status,
		permission_mode: 'confirm',
		permission_revision: 0,
		started_at: now(),
		updated_at: now(),
		error_code: fixture?.turn.error_code ?? null,
		active_operation: fixture?.turn.pending_approval ?? null
	};
}

function taskTranscriptPayload(taskId: string, fixture: { turn: TaskFixtureTurn } | undefined) {
	return {
		task_id: taskId,
		permission_mode: 'confirm',
		permission_revision: 0,
		checkpoint_revision: fixture?.turn.checkpoint_revision ?? 1,
		items: fixture?.turn.transcript ?? []
	};
}

function settleTaskFixture(toolCallId: string, messages: Array<Record<string, unknown>>) {
	for (const fixture of taskFixtures.values()) {
		if (fixture.turn.pending_approval?.tool_call_id !== toolCallId) continue;
		const nextMessages = [...(fixture.turn.messages ?? []), ...messages];
		const finalMessage = [...nextMessages]
			.reverse()
			.find(
				(message) => message.role === 'assistant' && !(message.tool_calls as unknown[])?.length
			);
		fixture.turn = { ...fixture.turn, pending_approval: null, messages: nextMessages };
		fixture.finalMessageId =
			typeof finalMessage?.message_id === 'string'
				? finalMessage.message_id
				: fixture.finalMessageId;
	}
}

function registerTaskFixture(
	taskId: string,
	triggerMessageId: string,
	turn: TaskFixtureTurn,
	conversationId = sessionId
) {
	const finalMessage = [...(turn.messages ?? [])]
		.reverse()
		.find((message) => message.role === 'assistant' && !(message.tool_calls as unknown[])?.length);
	taskFixtures.set(taskId, {
		triggerMessageId,
		turn,
		finalMessageId: typeof finalMessage?.message_id === 'string' ? finalMessage.message_id : null
	});
	taskOwners.set(taskId, conversationId);
	latestTaskByConversation.set(conversationId, taskId);
}

function acceptedTask(taskId: string, triggerMessageId: string, turn: TaskFixtureTurn) {
	registerTaskFixture(taskId, triggerMessageId, turn);
	return json({ task_id: taskId, trigger_message_id: triggerMessageId, status: 'accepted' });
}

function sseTurn(turn: TaskFixtureTurn) {
	const taskId = `fixture-task-${++taskSequence}`;
	const triggerMessageId =
		[...(turn.messages ?? [])].reverse().find((message) => message.role === 'user')?.message_id ??
		'';
	const conversationId =
		turn.messages?.find((message) => typeof message.conversation_id === 'string')
			?.conversation_id ?? sessionId;
	const accepted = acceptedTask(taskId, String(triggerMessageId), turn);
	taskOwners.set(taskId, String(conversationId));
	latestTaskByConversation.set(String(conversationId), taskId);
	return accepted;
}

async function sendAgentMessage(page: Page, text: string) {
	await page.getByRole('textbox', { name: 'Message', exact: true }).fill(text);
	await page.getByRole('button', { name: 'Send' }).click();
}

function agentMessage(
	messageId: string,
	role: 'user' | 'assistant' | 'tool',
	content: string,
	overrides: Record<string, unknown> = {}
) {
	return {
		message_id: messageId,
		conversation_id: sessionId,
		role,
		content,
		created_at: now(),
		tool_call_id: null,
		tool_calls: [],
		tool_result: null,
		source_contexts: [],
		...overrides
	};
}

function agentTurn(prompt: string, sequence: number) {
	const user = agentMessage(`msg_user_${sequence}`, 'user', prompt);
	if (prompt === 'Hello') {
		return {
			status: 'completed',
			completion_reason: 'model_answer',
			warnings: [],
			messages: [
				user,
				agentMessage(
					`msg_assistant_${sequence}`,
					'assistant',
					'Hello. I can help you work with this workspace.'
				)
			],
			pending_approval: null,
			error_code: null
		};
	}

	if (prompt === 'Suggest a focused objective') {
		const callId = `call_draft_${sequence}`;
		return {
			status: 'completed',
			completion_reason: 'model_answer',
			warnings: [],
			messages: [
				user,
				agentMessage(`msg_call_${sequence}`, 'assistant', '', {
					tool_calls: [
						{
							tool_call_id: callId,
							name: 'propose_objective_drafts',
							arguments: { question: 'energy input effects' },
							position: 0
						}
					]
				}),
				agentMessage(`msg_result_${sequence}`, 'tool', '', {
					tool_call_id: callId,
					tool_result: {
						tool_call_id: callId,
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
				agentMessage(
					`msg_assistant_${sequence}`,
					'assistant',
					'I drafted one focused, single-outcome question. How does energy input affect grain morphology? Proposal context: workspace_supported'
				)
			],
			pending_approval: null,
			error_code: null
		};
	}

	const callId = `call_write_${sequence - 3}`;
	const arguments_ = {
		question: 'How does energy input affect grain morphology?',
		variables: ['energy input'],
		outcomes: ['grain morphology']
	};
	const approval = {
		tool_call_id: callId,
		conversation_id: sessionId,
		assistant_message_id: `msg_call_${sequence}`,
		position: 0,
		name: 'create_objective_candidate',
		arguments: arguments_,
		arguments_digest: 'digest_exact_1',
		status: 'approval_required',
		started_at: null,
		finished_at: null,
		error_code: null,
		decision_user_id: null,
		decision_arguments_digest: null,
		decided_at: null
	};
	return {
		status: 'approval_required',
		completion_reason: null,
		warnings: [],
		messages: [
			user,
			agentMessage(`msg_call_${sequence}`, 'assistant', '', {
				tool_calls: [
					{
						tool_call_id: callId,
						name: 'create_objective_candidate',
						arguments: arguments_,
						position: 0
					}
				]
			})
		],
		pending_approval: approval,
		error_code: null
	};
}

function approvedAgentTurn(callId: string) {
	return {
		status: 'completed',
		completion_reason: 'model_answer',
		warnings: [],
		messages: [
			agentMessage('msg_result_approved', 'tool', '', {
				tool_call_id: callId,
				tool_result: {
					tool_call_id: callId,
					status: 'succeeded',
					data: { objective_id: 'obj_agent_1' },
					resource_refs: [
						{
							resource_type: 'research_objective',
							resource_id: 'obj_agent_1',
							href: `/workspaces/${workspaceId}/objectives/obj_agent_1`
						}
					],
					warnings: [],
					error_code: null,
					error_message: null
				}
			}),
			agentMessage(
				'msg_assistant_approved',
				'assistant',
				`The objective candidate was created for your review. [Open research objective](/workspaces/${workspaceId}/objectives/obj_agent_1)`
			)
		],
		pending_approval: null,
		error_code: null
	};
}

function now() {
	return '2026-05-14T00:00:00Z';
}

function authPayload() {
	return {
		user_id: 'user_1',
		email: 'reader@example.com',
		display_name: 'Reader'
	};
}

function readAuditState(url: URL, referer?: string) {
	if (url.searchParams.has('audit_state')) return url.searchParams.get('audit_state');
	if (!referer) return null;
	try {
		return new URL(referer).searchParams.get('audit_state');
	} catch {
		return null;
	}
}

function workspace(auditState?: string | null) {
	const documents =
		auditState === 'processing'
			? [uploadedFile(auditState), processingDocument()]
			: [uploadedFile(auditState)];
	return {
		workspace_id: workspaceId,
		id: workspaceId,
		name: '316L LPBF evidence set',
		description: 'Interaction audit fixture',
		status:
			auditState === 'uploaded' ? 'uploaded' : auditState === 'processing' ? 'processing' : 'ready',
		paper_count: documents.length,
		documents,
		created_at: now(),
		updated_at: now()
	};
}

function uploadedFile(auditState?: string | null) {
	const ready = auditState !== 'uploaded';
	return {
		document_id: 'doc_1',
		filename: 'paper-a.pdf',
		storage_key: `${workspaceId}/input/doc_1`,
		sha256: 'a'.repeat(64),
		media_type: 'application/pdf',
		status: ready ? 'ready' : 'stored',
		size_bytes: 2048,
		created_at: now(),
		updated_at: now(),
		parser_version: ready ? 'source-runtime.v1' : null,
		document_analysis_version: ready ? 'paper-map.v1' : null,
		source_fingerprint: ready ? 'source-doc-1' : null,
		profile_fingerprint: ready ? 'profile-doc-1' : null,
		preparation_fingerprint: ready ? 'fingerprint-doc-1' : null
	};
}

function processingDocument() {
	return {
		document_id: 'doc_2',
		filename: 'paper-b.pdf',
		storage_key: `${workspaceId}/input/doc_2`,
		sha256: 'b'.repeat(64),
		media_type: 'application/pdf',
		status: 'processing',
		size_bytes: 4096,
		created_at: now(),
		updated_at: now(),
		parser_version: null,
		document_analysis_version: null,
		source_fingerprint: null,
		profile_fingerprint: null,
		preparation_fingerprint: null
	};
}

function preparationState() {
	return {
		workspace_id: workspaceId,
		document_id: 'doc_2',
		input_fingerprint: 'fingerprint-doc-2',
		status: 'processing',
		current_stage: 'paper_map',
		progress_percent: 40,
		progress_detail: { message: 'Building paper map.' },
		errors: [],
		warnings: [],
		preparation_fingerprint: null,
		started_at: now(),
		finished_at: null
	};
}

function documentProfiles() {
	return {
		workspace_id: workspaceId,
		total: 1,
		count: 1,
		summary: {
			total_documents: 1,
			doc_type_counts: {
				experimental: 1,
				review: 0,
				method: 0,
				computational: 0,
				mixed: 0,
				uncertain: 0
			},
			warnings: []
		},
		items: [documentProfile()]
	};
}

function documentProfile() {
	return {
		document_id: documentId,
		workspace_id: workspaceId,
		description: 'Paper A',
		doc_type: 'experimental',
		source_fingerprint: 'source-1',
		profile_fingerprint: 'profile-1',
		profile_version: 'document_profile.v2',
		generated_at: now()
	};
}

function documentContent() {
	return {
		workspace_id: workspaceId,
		document_id: documentId,
		title: 'Paper A',
		source_filename: 'paper-a.txt',
		content_text:
			'Abstract\nConductivity improved to 12 mS/cm.\nResults\nConductivity improved to 12 mS/cm under EIS.',
		blocks: [
			{
				block_id: 'abstract',
				block_type: 'abstract',
				heading_path: 'Abstract',
				heading_level: 1,
				order: 1,
				text: 'Conductivity improved to 12 mS/cm.',
				text_unit_ids: [],
				page: 1
			},
			{
				block_id: 'results',
				block_type: 'results',
				heading_path: 'Results',
				heading_level: 1,
				order: 2,
				text: 'Conductivity improved to 12 mS/cm under EIS.',
				text_unit_ids: [],
				page: 3
			}
		],
		warnings: []
	};
}

function documentMarkdown() {
	return {
		workspace_id: workspaceId,
		document_id: documentId,
		title: 'Paper A',
		source_filename: 'paper-a.pdf',
		parser: 'docling',
		markdown:
			'# Paper A\n\n## Abstract\n\nConductivity improved to 12 mS/cm.\n\n## Results\n\nConductivity improved to 12 mS/cm under EIS.',
		source_map: [
			{
				markdown_anchor: 'block-abstract',
				artifact_type: 'block',
				artifact_id: 'abstract',
				block_id: 'abstract',
				block_type: 'paragraph',
				page: 1,
				heading_path: 'Abstract',
				text_unit_ids: []
			}
		],
		warnings: []
	};
}

function objectives(auditState?: string | null) {
	const isRunning = auditState === 'objective-running';
	return {
		workspace_id: workspaceId,
		objectives: [
			{
				workspace_id: workspaceId,
				objective_id: objectiveId,
				question: 'How does heat treatment affect LPBF 316L tensile strength?',
				material_scope: ['316L stainless steel'],
				variables: ['heat treatment'],
				outcomes: ['yield strength'],
				mechanisms: ['precipitate evolution'],
				constraints: ['LPBF 316L'],
				requested_comparator: 'Compare as-built and heat-treated LPBF 316L.',
				seed_document_ids: [documentId],
				excluded_document_ids: [],
				confidence: 0.91,
				reason: null,
				confirmation_status: 'confirmed',
				active_analysis_version: 1,
				published_analysis_version: isRunning ? null : 1,
				created_at: now(),
				updated_at: now()
			}
		]
	};
}

function objectiveDetail() {
	const objective = objectives().objectives[0];
	return {
		...objective,
		mechanisms: ['precipitate evolution'],
		constraints: ['LPBF 316L'],
		reason: null,
		source_relationship_ids: [],
		parent_objective_id: null,
		parent_analysis_version: null,
		derivation_basis: []
	};
}

function objectiveFinding() {
	return {
		workspace_id: workspaceId,
		objective_id: objectiveId,
		analysis_version: 1,
		finding_id: 'finding-1',
		statement: 'Annealing was associated with higher tensile strength.',
		factors: ['heat treatment'],
		outcome: 'tensile strength',
		direction: 'increase',
		assertion_strength: 'associative',
		attribution_scope: 'isolated_effect',
		synthesis_status: 'insufficient_confirmation',
		certainty: 0.88,
		display_rank: 0,
		mechanisms: [
			{
				source_term: 'annealing',
				relation_type: 'associated_with',
				target_term: 'tensile strength',
				direction: 'increase',
				assertion_strength: 'associative',
				supporting_evidence_ids: ['evidence-1']
			}
		],
		scientific_context: {
			material: [{ name: 'alloy', value: '316L', unit: null }],
			sample: [{ name: 'state', value: 'annealed', unit: null }],
			process: [{ name: 'process', value: 'LPBF', unit: null }],
			test: [{ name: 'method', value: 'tensile test', unit: null }]
		},
		limitations: ['Single paper only.'],
		paper_contributions: [
			{
				document_id: documentId,
				analysis_status: 'analyzed',
				supporting_evidence_ids: ['evidence-1'],
				contradicting_evidence_ids: [],
				context_evidence_ids: [],
				condition_boundary_evidence_ids: []
			}
		]
	};
}

function chatSession() {
	return {
		conversation_id: sessionId,
		user_id: 'user_1',
		workspace_id: workspaceId,
		created_at: now(),
		updated_at: now()
	};
}
