import { mkdirSync } from 'node:fs';
import { join } from 'node:path';

import { expect, test, type Page } from '@playwright/test';

const workspaceId = 'col_123';
const documentId = 'doc_1';
const screenshotDir = process.env.SOURCE_AGENT_SCREENSHOT_DIR ?? '';

if (screenshotDir) mkdirSync(screenshotDir, { recursive: true });

function json(body: unknown, status = 200) {
	return {
		status,
		contentType: 'application/json',
		body: JSON.stringify({
			code: status >= 400 ? 200205 : 200,
			message: status >= 400 ? 'Unavailable' : 'success',
			data: body,
			meta: null
		})
	};
}

async function mockPaperReaderApis(
	page: Page,
	sourceReady = true,
	onChatMessage: (payload: Record<string, unknown>) => void = () => {}
) {
	const session = {
		conversation_id: 'chat_source',
		workspace_id: workspaceId,
		created_at: '2026-08-31T00:00:00+00:00',
		updated_at: '2026-08-31T00:00:00+00:00'
	};
	let messages: Record<string, unknown>[] = [];
	let taskId = '';
	let taskStatus = 'completed';
	await page.route('**/*', async (route) => {
		const path = new URL(route.request().url()).pathname;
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
				body: JSON.stringify({
					user_id: 'user_1',
					email: 'reader@example.com',
					display_name: 'Reader'
				})
			});
		}
		if (path === '/api/v1/model-connections') {
			return route.fulfill(
				json({ items: [{ connection_id: 'lab-a', display_name: 'Lab A', model: 'model-a' }] })
			);
		}
		if (path === '/api/v1/workspaces') {
			return route.fulfill(
				json({
					items: [
						{
							workspace_id: workspaceId,
							name: 'LPBF source review',
							status: 'ready',
							documents: [{ document_id: documentId, status: 'ready' }]
						}
					]
				})
			);
		}
		if (path === '/api/v1/conversations' && route.request().method() === 'GET') {
			return route.fulfill(json({ items: [], total: 0, offset: 0, limit: 50 }));
		}
		if (path === '/api/v1/conversations' && route.request().method() === 'POST') {
			return route.fulfill(json(session, 201));
		}
		if (path === '/api/v1/conversations/chat_source' && route.request().method() === 'GET') {
			return route.fulfill(json({ ...session, current_task_id: taskId || null }));
		}
		if (
			path === '/api/v1/conversations/chat_source/permissions' &&
			route.request().method() === 'GET'
		) {
			return route.fulfill(json({ mode: 'confirm', actions: [], expires_at: null, revision: 0 }));
		}
		if (
			path === '/api/v1/conversations/chat_source/messages' &&
			route.request().method() === 'GET'
		) {
			return route.fulfill(
				json({
					conversation: { ...session, current_task_id: taskId || null },
					items: messages,
					feedback: [],
					pending_approval: null
				})
			);
		}
		if (
			path === '/api/v1/conversations/chat_source/messages' &&
			route.request().method() === 'POST'
		) {
			const payload = route.request().postDataJSON() as Record<string, unknown>;
			onChatMessage(payload);
			const sourceContexts = Array.isArray(payload.source_contexts) ? payload.source_contexts : [];
			const turn = {
				status: 'completed',
				messages: [
					{
						message_id: 'msg_source_user',
						conversation_id: 'chat_source',
						role: 'user',
						content: payload.message,
						created_at: '2026-08-31T00:00:01+00:00',
						tool_call_id: null,
						tool_calls: [],
						tool_result: null,
						source_contexts: sourceContexts
					},
					{
						message_id: 'msg_source_answer',
						conversation_id: 'chat_source',
						role: 'assistant',
						content: 'This passage reports a measured conductivity result.',
						created_at: '2026-08-31T00:00:02+00:00',
						tool_call_id: null,
						tool_calls: [],
						tool_result: null,
						source_contexts: []
					}
				],
				pending_approval: null,
				error_code: null
			};
			const accepted = {
				task_id: 'task_source',
				trigger_message_id: 'msg_source_user',
				status: 'accepted'
			};
			taskId = accepted.task_id;
			taskStatus = 'completed';
			messages = turn.messages;
			return route.fulfill(json(accepted));
		}
		if (path === '/api/v1/conversations/chat_source/tasks')
			return route.fulfill(json({ items: [], limit: 100, offset: 0 }));
		if (path === '/api/v1/conversations/chat_source/tasks/task_source/events')
			return route.fulfill({
				contentType: 'text/event-stream',
				body: 'event: task.snapshot\ndata: {"task_id":"task_source","status":"completed","checkpoint_revision":1}\n\n'
			});
		if (path === '/api/v1/conversations/chat_source/tasks/task_source/transcript')
			return route.fulfill(
				json({
					task_id: 'task_source',
					permission_mode: 'confirm',
					permission_revision: 0,
					checkpoint_revision: 1,
					items: []
				})
			);
		if (path === '/api/v1/conversations/chat_source/tasks/task_source')
			return route.fulfill(
				json({
					task_id: 'task_source',
					conversation_id: 'chat_source',
					status: taskStatus,
					checkpoint_revision: 1,
					active_operation: null,
					permission_mode: 'confirm',
					permission_revision: 0,
					trigger_message_id: 'msg_source_user',
					final_message_id: 'msg_source_answer',
					started_at: '2026-08-31T00:00:01+00:00',
					updated_at: '2026-08-31T00:00:02+00:00',
					error_code: null
				})
			);
		if (path === `/api/v1/workspaces/${workspaceId}`) {
			return route.fulfill(
				json({
					workspace_id: workspaceId,
					name: 'LPBF source review',
					status: 'ready',
					documents: [{ document_id: documentId, status: sourceReady ? 'ready' : 'stored' }]
				})
			);
		}
		if (path === `/api/v1/workspaces/${workspaceId}/documents/${documentId}/content`) {
			if (!sourceReady) return route.fulfill(json({ detail: 'source unavailable' }, 404));
			return route.fulfill(
				json({
					workspace_id: workspaceId,
					document_id: documentId,
					title: 'Paper A',
					source_filename: 'paper-a.pdf',
					content_text: 'Methods text. Results text.',
					blocks: [
						{
							block_id: 'methods',
							block_type: 'paragraph',
							heading_path: 'Methods',
							heading_level: 2,
							order: 1,
							text: 'The sample was annealed at 700 C.',
							text_unit_ids: ['tu-1'],
							page: 2
						},
						{
							block_id: 'results',
							block_type: 'paragraph',
							heading_path: 'Results',
							heading_level: 2,
							order: 2,
							text: 'Conductivity improved to 12 mS/cm under EIS.',
							text_unit_ids: ['tu-2'],
							page: 3
						}
					],
					warnings: []
				})
			);
		}
		if (path === `/api/v1/workspaces/${workspaceId}/documents/${documentId}/markdown`) {
			if (!sourceReady) return route.fulfill(json({ detail: 'markdown unavailable' }, 404));
			return route.fulfill(
				json({
					workspace_id: workspaceId,
					document_id: documentId,
					title: 'Paper A',
					source_filename: 'paper-a.pdf',
					parser: 'docling',
					markdown:
						'# Paper A\n\n## Methods\n\nThe sample was annealed at 700 C.\n\n## Results\n\nConductivity improved to 12 mS/cm under EIS.',
					source_map: [
						{
							markdown_anchor: 'block-results',
							artifact_type: 'block',
							artifact_id: 'results',
							block_id: 'results',
							block_type: 'paragraph',
							page: 3,
							heading_path: 'Results',
							text_unit_ids: ['tu-2']
						}
					],
					warnings: []
				})
			);
		}
		if (path === `/api/v1/workspaces/${workspaceId}/documents/${documentId}/source`) {
			return route.fulfill(json({ detail: 'PDF unavailable in fixture' }, 404));
		}
		return route.fulfill(json({ detail: `unhandled test route: ${path}` }, 404));
	});
}

async function expectNoHorizontalOverflow(page: Page) {
	const overflows = await page.evaluate(
		() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) > innerWidth + 1
	);
	expect(overflows).toBe(false);
}

test('paper reader shows parsed Source and exact Finding source selection', async ({ page }) => {
	await mockPaperReaderApis(page);
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto(
		`/workspaces/${workspaceId}/documents/${documentId}?view=parsed-paper&source_ref=results&quote=Conductivity+improved+to+12+mS%2Fcm+under+EIS.&return_to=%2Fworkspaces%2F${workspaceId}%2Fobjectives%2Fobj_1`
	);

	await expect(page.getByText('Paper A').first()).toBeVisible();
	await expect(page.getByRole('tab', { name: 'Parsed Paper' })).toHaveAttribute(
		'aria-selected',
		'true'
	);
	await expect(page.getByRole('heading', { name: 'Results' })).toBeVisible();
	await expect(page.getByText('Conductivity improved to 12 mS/cm under EIS.')).toBeVisible();
	await expect(page.getByRole('link', { name: 'Documents' }).last()).toHaveAttribute(
		'href',
		`/workspaces/${workspaceId}/objectives/obj_1`
	);
	await expectNoHorizontalOverflow(page);

	await page.setViewportSize({ width: 390, height: 844 });
	await expectNoHorizontalOverflow(page);
});

test('paper reader reports when neither Source projection is available', async ({ page }) => {
	await mockPaperReaderApis(page, false);
	await page.goto(`/workspaces/${workspaceId}/documents/${documentId}`);

	await expect(page.getByRole('heading', { name: 'Source view is unavailable' })).toBeVisible();
});

test('a selected document Source reaches the embedded Workspace Agent without a Core write', async ({
	page
}) => {
	let postedMessage: Record<string, unknown> | null = null;
	const consoleErrors: string[] = [];
	const requests: string[] = [];
	page.on('console', (message) => {
		if (message.type() === 'error') consoleErrors.push(message.text());
	});
	page.on('request', (request) => {
		const url = new URL(request.url());
		if (url.pathname.startsWith('/api/'))
			requests.push(`${request.method()} ${url.pathname}${url.search}`);
	});
	const failedResponses: string[] = [];
	page.on('response', (response) => {
		if (response.status() >= 400) {
			failedResponses.push(`${response.status()} ${new URL(response.url()).pathname}`);
		}
	});
	await mockPaperReaderApis(page, true, (payload) => {
		postedMessage = payload;
	});
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto(`/workspaces/${workspaceId}/documents/${documentId}?view=parsed-paper`);

	const askAction = page.getByTestId('ask-research-agent-source-results');
	await askAction.locator('..').hover();
	await expect(askAction).toBeVisible();
	if (screenshotDir) {
		await page.screenshot({
			path: join(screenshotDir, 'source-action-paper-desktop.png'),
			fullPage: true
		});
	}
	await askAction.click();
	await expect(page).toHaveURL(
		`/workspaces/${workspaceId}/documents/${documentId}?view=parsed-paper`
	);
	await expect(page.locator('.agent-pane')).toBeVisible();

	const attachments = page.getByTestId('pending-source-attachments');
	await expect(attachments).toContainText('Paper A');
	const pendingContext = page.getByTestId('pending-source-context');
	await expect(pendingContext).not.toBeVisible();
	await attachments.locator('summary').click();
	await expect(pendingContext).toContainText('Results');
	await expect(pendingContext).toContainText('Page 3');
	await expect(pendingContext).toContainText('Conductivity improved to 12 mS/cm under EIS.');
	await expectNoHorizontalOverflow(page);
	if (screenshotDir) {
		await page.screenshot({
			path: join(screenshotDir, 'source-context-agent-desktop.png'),
			fullPage: true
		});
	}

	await page.setViewportSize({ width: 390, height: 844 });
	await expect(pendingContext).toBeVisible();
	await expectNoHorizontalOverflow(page);
	if (screenshotDir) {
		await page.screenshot({
			path: join(screenshotDir, 'source-context-agent-mobile.png'),
			fullPage: true
		});
	}

	await page.getByLabel('Message').fill('What does this result support?');
	await page.getByRole('button', { name: 'Send' }).click();
	await expect(
		page.getByText('This passage reports a measured conductivity result.')
	).toBeVisible();

	expect(postedMessage).toMatchObject({
		message: expect.stringContaining('What does this result support?'),
		source_contexts: [
			{
				workspace_id: workspaceId,
				document_id: documentId,
				source_kind: 'text_window',
				source_ref: 'results',
				page: 3,
				quote: 'Conductivity improved to 12 mS/cm under EIS.'
			}
		]
	});
	expect(postedMessage!.message).toContain(
		'Also inspect other relevant sections, tables and figure captions'
	);
	expect(consoleErrors, `failed responses: ${failedResponses.join(', ')}`).toEqual([]);
});
