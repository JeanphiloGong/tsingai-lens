import { expect, test, type Page } from '@playwright/test';
import type { ObjectiveWorkItem } from '../src/routes/_shared/researchWorkItems';

const list = '/workspaces/lab/objectives';
const detail = `${list}/power`;
const tasks = '/api/v1/research-work-items/study/tasks';
const question = 'How does laser power affect the porosity of LPBF 316L?';
const finding = 'Porosity fell at higher laser power under matched conditions.';

async function study(page: Page, initial: Partial<ObjectiveWorkItem> = {}) {
	const workspace = { workspace_id: 'lab', name: 'LPBF 316L', documents: [] };
	const objective = {
		objective_id: 'power',
		question,
		material_scope: ['316L'],
		variables: ['laser power'],
		outcomes: ['porosity'],
		seed_document_ids: ['paper-a'],
		confirmation_status: 'candidate',
		active_analysis_version: null as number | null,
		published_analysis_version: null as number | null
	};
	const item: ObjectiveWorkItem = {
		work_item_id: 'study',
		status: 'active',
		current_stage: 'defining_scope',
		revision: 0,
		document_count: 2,
		requires_user_confirmation: false,
		blocked_reason: null,
		task_id: null,
		task_status: null,
		error_code: null,
		...initial
	};
	const requests = {
		starts: [] as unknown[],
		streams: [] as string[],
		versions: [] as string[],
		unexpected: [] as string[]
	};
	const state = {
		item,
		objective,
		requests,
		linked: true,
		reject: false,
		disconnect: false,
		hold: Promise.resolve()
	};
	page.on('pageerror', (error) => requests.unexpected.push(error.message));
	await page.route('**/user-api/v1/**', (route) =>
		route.fulfill({
			json: route.request().url().endsWith('/permissions')
				? { permission_codes: [] }
				: { user_id: 'reader', display_name: 'Reader', email: 'reader@example.test' }
		})
	);
	await page.route('**/api/v1/**', async (route) => {
		const request = route.request();
		const url = new URL(request.url());
		const path = url.pathname;
		const reply = (data: unknown, meta: unknown = null, code = 200) =>
			route.fulfill({ json: { code, message: 'test', data, meta } });
		const meta = state.linked ? { objective_work_items: { power: item } } : null;
		if (path === '/api/v1/workspaces') return reply({ items: [workspace] });
		if (path === '/api/v1/workspaces/lab') return reply(workspace);
		if (path === '/api/v1/workspaces/lab/documents') return reply({ items: [], count: 0 });
		if (path === `/api/v1${list}`)
			return reply({ workspace_id: 'lab', objectives: [objective] }, meta);
		if (path === `/api/v1${detail}`) return reply({ workspace_id: 'lab', ...objective }, meta);
		if (path === `/api/v1${detail}/experiment-analysis`) {
			requests.versions.push(url.search);
			return reply({
				workspace_id: 'lab',
				objective_id: 'power',
				analysis_version: objective.published_analysis_version,
				selections: [],
				experiments: [],
				comparison_groups: [],
				findings: [
					{
						finding_id: 'f1',
						statement: finding,
						synthesis_status: 'agreement',
						outcome: 'porosity',
						direction: 'decrease',
						certainty: 0.85,
						factors: ['laser power'],
						mechanisms: [],
						selection_ids: [],
						comparison_group_ids: [],
						limitations: ['Matched conditions only.']
					}
				]
			});
		}
		if (path === tasks && request.method() === 'POST') {
			requests.starts.push(request.postDataJSON());
			if (item.task_status === 'completed' && !item.blocked_reason) {
				if (state.reject) {
					item.blocked_reason = 'research_selection_reference_invalid';
					return reply({ code: item.blocked_reason }, null, 200100);
				}
				const task_id = item.task_id;
				advance();
				return reply({ task_id, status: 'completed' });
			}
			item.task_id = `task-${requests.starts.length}`;
			item.task_status = 'accepted';
			item.blocked_reason = null;
			return reply({ task_id: item.task_id, status: item.task_status });
		}
		if (path === `${tasks}/${item.task_id}/events` && request.method() === 'GET') {
			requests.streams.push(path + url.search);
			item.task_status = 'running';
			await state.hold;
			if (state.disconnect) return route.abort();
			const event = { task_id: item.task_id, work_item_id: item.work_item_id };
			advance();
			return route.fulfill({
				contentType: 'text/event-stream',
				body: `event: message.completed\r\ndata: ${JSON.stringify(event)}\r\n\r\n`
			});
		}
		requests.unexpected.push(`${request.method()} ${path}`);
		return route.abort();
	});
	function advance() {
		item.revision++;
		item.task_id = item.task_status = null;
		item.current_stage = [
			'defining_scope',
			'selecting_experiments',
			'synthesizing_findings',
			'completed'
		][item.revision];
		if (item.revision >= 2) objective.active_analysis_version = 2;
		if (item.revision === 3) {
			item.status = 'completed';
			objective.published_analysis_version = 2;
		}
	}
	return state;
}

test('overview opens the question, each click runs one stage, and only published findings open', async ({
	page
}) => {
	const { requests } = await study(page);
	await page.goto('/workspaces/lab');
	await page.getByRole('link', { name: 'Analyze evidence' }).click();
	await expect(page.getByRole('button', { name: 'Start analysis' })).toBeVisible();
	await page.getByRole('button', { name: 'Refresh' }).click();
	await expect(page.getByText('Scope: 2 papers')).toBeVisible();
	expect(requests.starts).toEqual([]);
	expect(requests.streams).toEqual([]);
	await page.getByRole('button', { name: 'Start analysis' }).press('Enter');
	await expect(page.getByText('2/3 · Select experiments')).toBeVisible();
	expect(requests.starts).toEqual([{ expected_revision: 0 }]);
	await page.getByRole('link', { name: question }).click();
	await page.getByRole('button', { name: 'Continue analysis' }).click();
	await expect(page.getByText('3/3 · Synthesize findings')).toBeVisible();
	expect(requests.versions).toEqual([]);
	await page.getByRole('button', { name: 'Continue analysis' }).click();
	await expect(page.getByText(finding)).toBeVisible();
	await page.locator('.finding-card').click();
	await expect(page).toHaveURL(/\/objectives\/power\?finding_id=f1$/);
	await expect(page.locator('.finding-detail')).toContainText('Matched conditions only.');
	expect(requests.starts).toEqual([0, 1, 2].map((expected_revision) => ({ expected_revision })));
	expect(requests.streams).toEqual(
		[1, 2, 3].map((n) => `${tasks}/task-${n}/events?after_revision=0`)
	);
	expect(requests.versions).toEqual(['?analysis_version=2']);
	await page.goto(list);
	await page.getByRole('link', { name: 'View results' }).click();
	await expect(page.getByText(finding)).toBeVisible();
	await expect(page.locator('.analysis-actions button')).toHaveCount(0);
	expect(requests.unexpected).toEqual([]);
});

test('double click and filtering a pending question keep a single active task', async ({
	page
}) => {
	const state = await study(page);
	let finish!: () => void;
	state.hold = new Promise<void>((resolve) => {
		finish = resolve;
	});
	await page.goto(list);
	const start = page.getByRole('button', { name: 'Start analysis' });
	await start.dblclick();
	await expect(start).toBeDisabled();
	await expect.poll(() => state.requests.streams.length).toBe(1);
	await page.getByRole('searchbox').fill('unrelated');
	await expect(page.getByText('No matching research objectives')).toBeVisible();
	await page.getByRole('searchbox').clear();
	await expect(start).toBeDisabled();
	finish();
	await expect(page.getByText('2/3 · Select experiments')).toBeVisible();
	expect(state.requests.starts).toEqual([{ expected_revision: 0 }]);
	expect(state.requests.unexpected).toEqual([]);
});

test('saved selection fails validation before explicit retry names the rejected attempt', async ({
	page
}) => {
	const state = await study(page, {
		current_stage: 'selecting_experiments',
		revision: 1,
		task_id: 'draft',
		task_status: 'completed'
	});
	state.reject = true;
	await page.goto(list);
	await page.getByRole('button', { name: 'Continue analysis' }).click();
	await expect(page.getByText(/could not be linked/)).toBeVisible();
	expect(state.requests.starts).toEqual([{ expected_revision: 1 }]);
	expect(state.requests.streams).toEqual([]);
	await page.reload();
	await page.getByRole('button', { name: 'Retry analysis' }).click();
	await expect(page.getByText('3/3 · Synthesize findings')).toBeVisible();
	expect(state.requests.starts).toEqual([
		{ expected_revision: 1 },
		{ expected_revision: 1, retry_task_id: 'draft' }
	]);
	expect(state.requests.streams).toEqual([`${tasks}/task-2/events?after_revision=0`]);
	expect(state.requests.unexpected).toEqual([]);
});

test('a saved draft advances on validation alone, without an event stream', async ({ page }) => {
	const { requests } = await study(page, {
		current_stage: 'selecting_experiments',
		revision: 1,
		task_id: 'draft',
		task_status: 'completed'
	});
	await page.goto(detail);
	await page.getByRole('button', { name: 'Continue analysis' }).click();
	await expect(page.getByText('3/3 · Synthesize findings')).toBeVisible();
	expect(requests.starts).toEqual([{ expected_revision: 1 }]);
	expect(requests.streams).toEqual([]);
});

test('stale action only refreshes the stage, even when the Research revision is unchanged', async ({
	page
}) => {
	const { item, requests } = await study(page, {
		current_stage: 'selecting_experiments',
		revision: 1,
		task_id: 'draft',
		task_status: 'completed'
	});
	await page.goto(detail);
	const button = page.getByRole('button', { name: 'Continue analysis' });
	await expect(button).toBeVisible();
	item.blocked_reason = 'research_selection_binding_incomplete';
	await button.click();
	await expect(page.getByRole('button', { name: 'Retry analysis' })).toBeEnabled();
	expect(requests.starts).toEqual([]);
	expect(requests.streams).toEqual([]);
});

test('after disconnect, refreshing only reads and resume uses the original task', async ({
	page
}) => {
	const state = await study(page, { task_id: 'original', task_status: 'running' });
	state.disconnect = true;
	await page.goto(detail);
	const resume = page.getByRole('button', { name: 'Resume analysis' });
	await expect(resume).toBeVisible();
	expect(state.requests.streams).toEqual([]);
	await resume.click();
	await page.getByRole('button', { name: 'Refresh status' }).click();
	await expect(resume).toBeEnabled();
	expect(state.requests.streams).toHaveLength(1);
	state.disconnect = false;
	await resume.click();
	await expect(page.getByText('2/3 · Select experiments')).toBeVisible();
	expect(state.requests.streams).toEqual(
		Array(2).fill(`${tasks}/original/events?after_revision=0`)
	);
	expect(state.requests.starts).toEqual([]);
});

test('a missing association, an approval or an interrupted operation cannot be executed', async ({
	page
}) => {
	const state = await study(page, { task_id: 'paused', task_status: 'interrupted' });
	await page.goto(list);
	await expect(page.getByText(/task was interrupted/)).toBeVisible();
	await expect(page.locator('.analysis-actions button')).toHaveCount(0);
	state.item.task_status = 'approval_required';
	await page.reload();
	await expect(page.getByText(/task needs approval/)).toBeVisible();
	await expect(page.locator('.analysis-actions button')).toHaveCount(0);
	state.linked = false;
	await page.getByRole('link', { name: question }).click();
	await expect(page.getByText(/no unique linked analysis/)).toBeVisible();
	await expect(page.locator('.analysis-actions button')).toHaveCount(0);
	expect(state.requests.starts).toEqual([]);
	expect(state.requests.streams).toEqual([]);
});

test('abstention preserves access to the previous published version', async ({ page }) => {
	const { objective, requests } = await study(page, {
		current_stage: 'completed',
		status: 'completed',
		revision: 3
	});
	objective.active_analysis_version = 2;
	objective.published_analysis_version = 1;
	await page.goto(detail);
	await expect(page.getByText(/without a new published finding/)).toBeVisible();
	await expect(page.getByText(finding)).toBeVisible();
	expect(requests.versions).toEqual(['?analysis_version=1']);
	expect(requests.starts).toEqual([]);
});

test('only saved and newly completed operations for the active task count towards progress', async ({
	page
}) => {
	const { requests } = await study(page, { task_id: 'active', task_status: 'running' });
	let finish!: () => void;
	const hold = new Promise<void>((resolve) => {
		finish = resolve;
	});
	let reads = 0;
	await page.route(`**/api/v1${detail}`, async (route) => {
		if (++reads === 3) await hold;
		await route.fallback();
	});
	await page.route(`**${tasks}/active/events?after_revision=0`, (route) => {
		const current = { work_item_id: 'study', task_id: 'active' };
		const frames = [
			{
				...current,
				event: 'task.snapshot',
				operations: [{ status: 'succeeded' }, { status: 'running' }]
			},
			{ ...current, event: 'operation.completed', task_id: 'other' },
			{ ...current, event: 'operation.completed', work_item_id: 'other' },
			{ ...current, event: 'operation.completed' }
		];
		return route.fulfill({
			contentType: 'text/event-stream',
			body: frames
				.map((frame) => `event: ${frame.event}\r\ndata: ${JSON.stringify(frame)}\r\n\r\n`)
				.join('')
		});
	});
	await page.goto(detail);
	const resume = page.getByRole('button', { name: 'Resume analysis' });
	await resume.click();
	try {
		await expect(page.getByText('2 operations completed')).toBeVisible();
		await expect(resume).toBeDisabled();
	} finally {
		finish();
	}
	await expect(resume).toBeEnabled();
	expect(requests.starts).toEqual([]);
	expect(requests.unexpected).toEqual([]);
});

test('Chinese mobile controls stay inside the page in both themes', async ({ page }) => {
	await page.addInitScript(() => localStorage.setItem('retrieval.lang', 'zh'));
	const { requests } = await study(page, {
		task_id: 'failed',
		task_status: 'failed',
		error_code: 'provider_timeout'
	});
	await page.goto(list);
	for (const width of [390, 320]) {
		await page.setViewportSize({ width, height: 844 });
		await page.emulateMedia({ colorScheme: width === 320 ? 'dark' : 'light' });
		await expect(page.getByText('模型请求超时。')).toBeVisible();
		const retry = page.getByRole('button', { name: '重试分析' });
		await expect(retry).toBeEnabled();
		expect((await retry.boundingBox())!.height).toBeGreaterThanOrEqual(44);
		expect(
			await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
		).toBeLessThanOrEqual(0);
		if (width === 390) {
			await page.getByRole('link', { name: question }).click();
			await expect(page.locator('.objective-detail')).toBeVisible();
		}
	}
	expect(requests.starts).toEqual([]);
	expect(requests.unexpected).toEqual([]);
});
