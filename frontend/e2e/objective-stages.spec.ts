import { readFile } from 'node:fs/promises';
import { expect, test, type Page } from '@playwright/test';
import type { ObjectiveWorkItem } from '../src/routes/_shared/researchWorkItems';

const list = '/workspaces/lab/objectives';
const detail = `${list}/power`;
const tasks = '/api/v1/research-work-items/study/tasks';
const question = 'How does laser power affect the porosity of LPBF 316L?';
const finding = 'Porosity fell at higher laser power under matched conditions.';

const observations = [
	'Stress varies with scan strategy.',
	'The largest component follows the scan vector.',
	'Thermal history is associated with the distribution.'
];
const quote = observations.join(' ');
const source = {
	document_id: 'paper-b',
	source_kind: 'text_window',
	source_ref: 'abstract',
	quote,
	source_digest: 'd'.repeat(64),
	source_fingerprint: 'f'.repeat(64)
};
const completed = {
	current_stage: 'completed',
	status: 'completed',
	revision: 3,
	analysis_version: 2
};
function review(complete = false) {
	return {
		workspace_id: 'lab',
		objective_id: 'power',
		analysis_version: 2,
		projection_version: 'objective-evidence.v2',
		status: 'succeeded',
		phase: 'abstained',
		disposition: complete ? 'insufficient_evidence' : 'coverage_incomplete',
		reasons: [
			complete
				? 'No thin-wall specimens were studied.'
				: 'Obtain methods and results before comparing paths.'
		],
		coverage: [
			{
				document_id: 'paper-b',
				status: complete ? 'excluded' : 'incomplete',
				reason: complete ? 'Only a single track was studied.' : 'Only the first page is available.',
				screening_note: complete ? 'Single track' : 'Simulation abstract',
				experiments: [],
				source_refs: [source],
				observations: complete
					? []
					: observations.map((statement) => ({
							statement,
							limitations: ['No quantitative stress values.'],
							result_kind: 'reported',
							source_refs: [source]
						}))
			}
		],
		gaps: complete
			? [
					{
						gap_id: 'gap_1',
						document_ids: ['paper-b'],
						missing_evidence: 'Matched thin-wall measurements',
						why_it_matters: 'Layer count affects thermal history.',
						resolution_criteria: 'Compare two currents at 1000 W.'
					}
				]
			: [],
		findings: [],
		selections: [],
		comparison_groups: [],
		experiments: []
	};
}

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
		analysis: review() as unknown,
		fingerprint: source.source_fingerprint,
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
		if (path === '/api/v1/workspaces/lab/documents')
			return reply({
				items: [
					{
						document_id: 'paper-b',
						filename: 'paper-b.pdf',
						status: 'ready',
						preparation_fingerprint: state.fingerprint
					}
				],
				count: 1
			});
		if (path === '/api/v1/workspaces/lab/documents/profiles' && request.method() === 'GET')
			return reply({ code: 'document_profiles_not_ready', workspace_id: 'lab' }, null, 200204);
		if (path === '/api/v1/workspaces/lab/documents/paper-b/preparation')
			return reply({
				workspace_id: 'lab',
				document_id: 'paper-b',
				status: 'ready',
				progress_percent: 100,
				preparation_fingerprint: state.fingerprint,
				errors: [],
				warnings: []
			});
		const paper = {
			workspace_id: 'lab',
			document_id: 'paper-b',
			title: 'Paper B',
			source_filename: 'paper-b.pdf',
			warnings: []
		};
		if (path === '/api/v1/workspaces/lab/documents/paper-b/content')
			return reply({
				...paper,
				content_text: quote,
				blocks: [
					{
						block_id: 'abstract',
						block_type: 'paragraph',
						heading_path: 'Abstract',
						order: 1,
						text: quote,
						text_unit_ids: ['tu-1'],
						page: 1
					}
				]
			});
		if (path === '/api/v1/workspaces/lab/documents/paper-b/markdown')
			return reply({
				...paper,
				parser: 'docling',
				markdown: `# Paper B\n\n## Abstract\n\n${quote}`,
				source_map: [
					{
						markdown_anchor: 'block-abstract',
						artifact_type: 'block',
						artifact_id: 'abstract',
						block_id: 'abstract',
						block_type: 'paragraph',
						page: 1,
						heading_path: 'Abstract',
						text_unit_ids: ['tu-1']
					}
				]
			});
		if (path === `/api/v1${detail}/experiment-analysis/export`) {
			expect(url.searchParams.get('analysis_version')).toBe('2');
			if (url.searchParams.get('format') === 'json') return reply(state.analysis);
			return route.fulfill({
				contentType: 'text/csv',
				body: 'analysis_version,record_type\n2,coverage\n2,gap\n'
			});
		}
		if (path === `/api/v1${list}`)
			return reply({ workspace_id: 'lab', objectives: [objective] }, meta);
		if (path === `/api/v1${detail}`) return reply({ workspace_id: 'lab', ...objective }, meta);
		if (path === `/api/v1${detail}/experiment-analysis`) {
			requests.versions.push(url.search);
			if (
				url.searchParams.get('analysis_version') === '2' &&
				objective.published_analysis_version !== 2
			)
				return reply(state.analysis);
			return reply({
				projection_version: 'paper-experiment-analysis.v1',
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
			if (
				item.task_status === 'completed' &&
				(!item.blocked_reason || request.postDataJSON().revalidate_task_id === item.task_id)
			) {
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
		item.blocked_reason = null;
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
			item.analysis_version = 2;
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
	await expect(
		page.getByText('1 paper(s) need a profile for new research questions')
	).toBeVisible();
	await expect(page.getByRole('alert')).toHaveCount(0);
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
	await expect(page.getByText(/cited result or source is missing/)).toBeVisible();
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
		revision: 3,
		analysis_version: 2
	});
	objective.active_analysis_version = 2;
	objective.published_analysis_version = 1;
	await page.goto(detail);
	await expect(page.getByText(/without a new published finding/)).toBeVisible();
	await expect(page.getByText('Materials incomplete')).toBeVisible();
	await expect(page.locator('.paper-review li')).toHaveCount(3);
	await expect(page.getByRole('link', { name: /Open source/ })).toHaveCount(1);
	await expect(page.getByText(finding)).toBeVisible();
	await expect(page.getByRole('alert')).toHaveCount(0);
	await page.locator('.finding-card').click();
	await expect(page.locator('.finding-detail')).toContainText('Matched conditions only.');
	expect(requests.versions).toEqual(['?analysis_version=2', '?analysis_version=1']);
	expect(requests.starts).toEqual([]);
});

test('a rejected selection can be rechecked without a new attempt or stream', async ({ page }) => {
	const { requests } = await study(page, {
		current_stage: 'selecting_experiments',
		revision: 1,
		task_id: 'saved',
		task_status: 'completed',
		blocked_reason: 'research_selection_outcome_mismatch'
	});
	await page.goto(detail);
	await expect(page.getByText(/different outcome/)).toBeVisible();
	await page.getByRole('button', { name: 'Recheck saved draft' }).press('Enter');
	await expect(page.getByText('3/3 · Synthesize findings')).toBeVisible();
	expect(requests.starts).toEqual([{ expected_revision: 1, revalidate_task_id: 'saved' }]);
	expect(requests.streams).toEqual([]);
});

test('a completed review without publication opens its only source and returns to the Objective', async ({
	page
}) => {
	const { requests } = await study(page, completed);
	await page.goto(list);
	await page.getByRole('link', { name: 'View results' }).press('Enter');
	await expect(page.getByText('Materials incomplete')).toBeVisible();
	await expect(page.getByRole('button', { name: 'Retry analysis' })).toHaveCount(0);
	await expect(page.locator('.gap,.finding-card,.experiment-results')).toHaveCount(0);
	for (const statement of observations)
		await expect(page.locator('.paper-review li').filter({ hasText: statement })).toBeVisible();
	const link = page.getByRole('link', { name: 'Open source 1' });
	await link.press('Enter');
	await expect(page).toHaveURL(/documents\/paper-b\?/);
	const params = new URL(page.url()).searchParams;
	expect(params.get('return_to')).toBe(detail);
	expect(params.get('source_ref')).toBe('abstract');
	expect(params.get('quote')).toBe(quote);
	await expect(page.getByRole('heading', { name: 'Abstract' })).toBeVisible();
	await page.locator('a.reader-back').click();
	await expect(page.getByText('Materials incomplete')).toBeVisible();
	expect(requests.versions).toEqual(['?analysis_version=2', '?analysis_version=2']);
	expect(requests.starts).toEqual([]);
	expect(requests.unexpected).toEqual([]);
});

test('an updated paper leaves the original quote visible without a stale link', async ({
	page
}) => {
	await page.addInitScript(() => localStorage.setItem('retrieval.lang', 'zh'));
	const state = await study(page, completed);
	state.fingerprint = 'updated';
	await page.setViewportSize({ width: 320, height: 844 });
	await page.emulateMedia({ colorScheme: 'dark' });
	await page.goto(detail);
	await expect(page.getByText('材料未查全')).toBeVisible();
	await expect(page.getByText(/原件不可用或已变更/)).toBeVisible();
	await expect(page.getByText(quote)).toBeVisible();
	await expect(page.getByRole('link', { name: /打开原文/ })).toHaveCount(0);
	expect(
		await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
	).toBeLessThanOrEqual(0);
});

test('a completed exclusion shows its basis and resolution and exports the same round', async ({
	page
}) => {
	const state = await study(page, completed);
	state.analysis = review(true);
	await page.goto(detail);
	await expect(page.getByText('Insufficient evidence')).toBeVisible();
	await expect(page.locator('.gap')).toContainText('paper-b.pdf');
	await expect(page.locator('.gap')).toContainText('Compare two currents at 1000 W.');
	await expect(page.getByRole('link', { name: 'Open source 1' })).toBeVisible();
	for (const format of ['JSON', 'CSV']) {
		const pending = page.waitForEvent('download');
		await page.getByRole('button', { name: `Download ${format} v2` }).click();
		const file = await pending;
		const data = await readFile(await file.path(), 'utf8');
		if (format === 'JSON') expect(JSON.parse(data)).toEqual(state.analysis);
		else expect(data).toContain('2,gap');
	}
	expect(state.requests.unexpected).toEqual([]);
});

test('a failed current read preserves the published finding and only retries the failed read', async ({
	page
}) => {
	const state = await study(page, completed);
	state.objective.published_analysis_version = 1;
	state.analysis = { ...review(), analysis_version: 1 };
	await page.goto(detail);
	await expect(page.getByRole('alert')).toBeVisible();
	await expect(page.getByText(finding)).toBeVisible();
	state.analysis = review();
	await page.getByRole('alert').getByRole('button').click();
	await expect(page.getByText('Materials incomplete')).toBeVisible();
	expect(state.requests.versions).toEqual([
		'?analysis_version=2',
		'?analysis_version=1',
		'?analysis_version=2'
	]);
});

test('the published thin-wall comparison uses percentage points for the difference', async ({
	page
}) => {
	const state = await study(page, completed);
	state.objective.published_analysis_version = 2;
	state.objective.question = 'How does current affect the alpha phase fraction at 1000 W?';
	state.objective.variables = ['Current'];
	state.objective.outcomes = ['Alpha phase fraction'];
	state.objective.material_scope = ['Multi-layer thin walls'];
	const revision = { experiment_id: 'F21', experiment_version: 1 };
	const outcome = 'Alpha phase fraction';
	const values = [85.9, 88.5];
	const table = {
		...source,
		source_kind: 'table',
		source_ref: 'table-2',
		quote: '1000 W: 0 A, 85.9%. 200 A, 88.5%.'
	};
	const observation = 'The reported fractions differ under matched power.';
	const limit = 'Independent manufacturing replicates are unknown.';
	await page.route(`**/api/v1${detail}/experiment-analysis?analysis_version=2`, (route) =>
		route.fulfill({
			json: {
				code: 200,
				message: 'success',
				meta: null,
				data: {
					...review(),
					phase: 'published',
					disposition: 'conclusion',
					reasons: [observation],
					coverage: [
						{
							...review().coverage[0],
							status: 'selected',
							reason: 'Matched power',
							experiments: [revision],
							screening_note: null,
							observations: [],
							source_refs: [table]
						}
					],
					selections: [
						{
							...revision,
							selection_id: 's',
							outcome,
							measurement_keys: ['m0', 'm1'],
							comparison_keys: ['current'],
							missing_context: []
						}
					],
					experiments: [
						{
							...revision,
							document_id: 'paper-b',
							label: 'F21',
							variants: [
								{ variant_key: 'v0', variant_label: '0 A' },
								{ variant_key: 'v1', variant_label: '200 A' }
							],
							test_conditions: [],
							measurements: values.map((value, i) => ({
								measurement_key: `m${i}`,
								variant_key: `v${i}`,
								test_key: 'SEM',
								outcome,
								value,
								unit: '%',
								result_kind: 'measured',
								binding_status: 'direct',
								source_refs: [table],
								statistics: {}
							})),
							comparisons: [
								{
									comparison_key: 'current',
									outcome,
									baseline_variant_key: 'v0',
									target_variant_key: 'v1',
									baseline_measurement_keys: ['m0'],
									target_measurement_keys: ['m1'],
									status: 'ready',
									relation_status: 'direct',
									changed_variables: [
										{ name: 'Current', baseline_value: 0, target_value: 200, unit: 'A' }
									],
									matched_conditions: [],
									source_refs: [table]
								}
							]
						}
					],
					findings: [
						{
							finding_id: 'f21',
							statement: observation,
							outcome,
							synthesis_status: 'single_study',
							certainty: 0.8,
							factors: ['Current'],
							selection_ids: ['s'],
							comparison_group_ids: [],
							limitations: [limit],
							mechanisms: []
						}
					]
				}
			}
		})
	);
	await page.goto(detail);
	await expect(page.getByRole('table')).toContainText('+2.6 percentage points');
	await page.locator('.finding-card').click();
	await expect(page.locator('.finding-detail')).toContainText(limit);
	await expect(page.getByRole('table')).toContainText('85.9 %');
	await expect(page.getByRole('table')).toContainText('88.5 %');
	expect(state.requests.unexpected).toEqual([]);
});

test('unfinished abstention does not fetch an incomplete fixed projection', async ({ page }) => {
	const { objective, requests } = await study(page, {
		current_stage: 'synthesizing_findings',
		revision: 2,
		task_id: 'finding-task',
		task_status: 'running'
	});
	objective.active_analysis_version = 2;
	objective.published_analysis_version = 1;
	await page.goto(detail);
	await expect(page.getByText('3/3 · Synthesize findings')).toBeVisible();
	expect(requests.versions).toEqual(['?analysis_version=1']);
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
