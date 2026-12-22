import { expect, test, type Page } from '@playwright/test';
import type { GraphNode, GraphEdge } from '../src/routes/_shared/workspaceGraph';

test.use({ locale: 'en-US' });

const graph = '/api/v1/workspaces/lab/graph';
const nodes: GraphNode[] = [
	{ id: 'root', kind: 'workspace', name: 'LPBF 316L', state: null },
	{ id: 'paper', kind: 'document', name: 'Power and porosity.pdf', state: 'ready' },
	{ id: 'section', kind: 'section', name: 'Results', state: null },
	{ id: 'table', kind: 'table', name: 'Table 2', state: null },
	{
		id: 'objective',
		kind: 'objective',
		name: 'How does power affect porosity?',
		state: 'confirmed'
	},
	{ id: 'finding', kind: 'finding', name: 'Lower porosity at 200 W', state: 'published' },
	{ id: 'experiment', kind: 'experiment', name: 'Laser power series', state: null },
	{ id: 'low', kind: 'measurement', name: 'Porosity: 0.8%', state: null },
	{ id: 'high', kind: 'measurement', name: 'Porosity: 0.3%', state: null }
];
const edges: GraphEdge[] = [
	{ id: 'p', source: 'root', target: 'paper', kind: 'contains_document' },
	{ id: 's', source: 'paper', target: 'section', kind: 'contains_section' },
	{ id: 't', source: 'section', target: 'table', kind: 'contains_table' },
	{ id: 'o', source: 'root', target: 'objective', kind: 'contains_objective' },
	{ id: 'f', source: 'objective', target: 'finding', kind: 'has_finding' },
	{ id: 'paper-exp', source: 'paper', target: 'experiment', kind: 'has_experiment' },
	{ id: 'exp', source: 'finding', target: 'experiment', kind: 'uses_experiment' },
	{ id: 'm1', source: 'experiment', target: 'low', kind: 'has_measurement' },
	{ id: 'm2', source: 'experiment', target: 'high', kind: 'has_measurement' },
	{ id: 'a', source: 'low', target: 'table', kind: 'supported_by' },
	{ id: 'b', source: 'high', target: 'table', kind: 'supported_by' }
];
const table = {
	node_id: 'table',
	document_id: 'paper',
	source_kind: 'table',
	source_ref: 'tab:2',
	source_version: 'v1',
	name: 'Table 2',
	page: 6,
	unavailable_reason: null
};
const citations = [
	{ ...table, quote: '160 W: 0.8%' },
	{ ...table, quote: '200 W: 0.3%' }
];

function branch(page: Page, id: string) {
	return page.locator(`.svelte-flow__node-toolbar[data-id="${id}"] button`);
}

const example = { nodes, edges };
async function mockGraph(page: Page, { nodes, edges } = example) {
	const workspace = {
		workspace_id: 'lab',
		name: 'LPBF 316L',
		documents: [{ document_id: 'paper', status: 'ready' }]
	};
	const requests: URL[] = [];
	await page.route('**/user-api/v1/**', (route) =>
		route.fulfill({
			json: route.request().url().endsWith('/permissions')
				? { permission_codes: [] }
				: { user_id: 'reader', email: 'reader@example.test', display_name: 'Reader' }
		})
	);
	await page.route('**/api/v1/**', async (route) => {
		const url = new URL(route.request().url());
		const reply = (data: unknown) =>
			route.fulfill({ json: { code: 200, message: 'OK', data, meta: null } });
		if (url.pathname === '/api/v1/workspaces') return reply({ items: [workspace] });
		if (url.pathname === '/api/v1/workspaces/lab') return reply(workspace);
		if (url.pathname === '/api/v1/workspaces/lab/objectives')
			return reply({ workspace_id: 'lab', objectives: [] });
		if (!url.pathname.startsWith(graph)) return route.abort();
		requests.push(url);
		if (url.pathname === graph && url.searchParams.get('depth') === '2') {
			const center = url.searchParams.get('root_node_id')!;
			const direct = edges.filter((edge) => edge.source === center || edge.target === center);
			const first = new Set(direct.flatMap((edge) => [edge.source, edge.target]));
			const links = edges.filter((edge) => first.has(edge.source) || first.has(edge.target));
			const ids = new Set([center, ...links.flatMap((edge) => [edge.source, edge.target])]);
			return reply({
				root_node_id: center,
				nodes: nodes.filter((node) => ids.has(node.id)),
				edges: links,
				next_cursor: null,
				truncated: false
			});
		}
		const [, id, action] = url.pathname.slice(graph.length + 1).split('/');
		const node = nodes.find((item) => item.id === (id ?? 'root'))!;
		const adjacent = edges.filter((edge) => edge.source === id || edge.target === id);
		if (!id || action === 'neighbors') {
			const direction = url.searchParams.get('direction');
			const type = url.searchParams.get('edge_types');
			const matched = adjacent.filter(
				(edge) =>
					(!type || type === edge.kind) &&
					(direction !== 'in' || edge.target === id) &&
					(direction !== 'out' || edge.source === id)
			);
			const ids = new Set([node.id, ...matched.flatMap((edge) => [edge.source, edge.target])]);
			return reply({
				root_node_id: node.id,
				nodes: nodes.filter((item) => ids.has(item.id)),
				edges: matched,
				next_cursor: null,
				truncated: false
			});
		}
		const relations: Record<string, GraphNode[]> = {};
		for (const edge of adjacent) {
			const other = edge.source === id ? edge.target : edge.source;
			(relations[edge.kind] ??= []).push(nodes.find((item) => item.id === other)!);
		}
		const detail = {
			node,
			attribute_items: [],
			relations: Object.fromEntries(
				Object.entries(relations).map(([kind, items]) => [kind, items.slice(0, 5)])
			),
			relation_counts: Object.fromEntries(
				Object.entries(relations).map(([kind, items]) => [kind, items.length])
			)
		};
		if (id === 'table') return reply({ ...detail, source: table });
		if (id === 'finding')
			return reply({
				...detail,
				finding: { objective_id: 'power', finding_id: 'porosity' },
				limitations: ['Single alloy'],
				evidence_edge_ids: ['exp', 'm1', 'm2', 'a', 'b'],
				sources: [
					...citations,
					{
						...table,
						node_id: 'old',
						name: 'Previous results',
						unavailable_reason: 'source_version_changed',
						quote: 'Original sample notes'
					}
				]
			});
		if (node.kind === 'measurement')
			return reply({ ...detail, sources: [citations[id === 'low' ? 0 : 1]] });
		return reply(detail);
	});
	return requests;
}

test('traces a shared table in both directions and selects published evidence by keyboard', async ({
	page
}) => {
	const errors: string[] = [];
	page.on('pageerror', (error) => errors.push(error.message));
	const requests = await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const canvas = page.getByRole('region', { name: 'Interactive workspace evidence graph' });
	const node = (name: string) => canvas.getByRole('button', { name, exact: true });
	const details = page.getByRole('complementary', { name: 'Node detail' });
	const expand = () => details.getByRole('button', { name: 'Expand neighbors' }).click();
	await expect(node('LPBF 316L')).toHaveAttribute('aria-pressed', 'true');
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(1);
	expect(requests[0].search).toBe('');
	await expand();
	await node('Power and porosity.pdf').click();
	await expand();
	await node('Results').click();
	await expand();
	await node('Table 2').click();
	await expect(details.getByRole('link', { name: 'Table 2' })).toHaveAttribute(
		'href',
		'/workspaces/lab/documents/paper?view=parsed-paper&source_ref=tab%3A2&source_version=v1'
	);
	await expect(details.locator('blockquote')).toHaveCount(0);
	await details.getByText('Expansion options').click();
	await details.getByRole('combobox', { name: 'Direction' }).selectOption('in');
	await details.getByRole('combobox', { name: 'Relationship' }).selectOption('supported_by');
	await expand();
	await node('Porosity: 0.3%').click();
	await expect(details.locator('blockquote')).toHaveText(['200 W: 0.3%']);
	await details.getByRole('combobox', { name: 'Direction' }).selectOption('both');
	await expand();
	await expect(canvas.locator('.svelte-flow__edge')).toHaveCount(8);
	await node('Laser power series').click();
	await expand();
	await expect(canvas.locator('.svelte-flow__edge')).toHaveCount(10);
	await page.getByRole('searchbox').fill('How does power');
	await page.getByRole('searchbox').press('Enter');
	await page.getByRole('searchbox').press('Escape');
	await expect(node('How does power affect porosity?')).toHaveAttribute('aria-pressed', 'true');
	await expand();
	// The experiment already exposed the Finding. Wait for the Objective's own edge.
	await expect(canvas.locator('.svelte-flow__edge')).toHaveCount(11);
	await node('Lower porosity at 200 W').press('Enter');
	await expect(details.getByRole('link', { name: 'Open in Objective' })).toHaveAttribute(
		'href',
		'/workspaces/lab/objectives/power?finding_id=porosity'
	);
	await expect(details.locator('blockquote')).toHaveText([
		'160 W: 0.8%',
		'200 W: 0.3%',
		'Original sample notes'
	]);
	await expect(
		details.getByText('This citation belongs to an older parsed version.')
	).toBeVisible();
	await expect(details.getByRole('link', { name: 'Previous results' })).toHaveCount(0);
	await expect(node('Table 2')).toHaveCount(1);
	await page.getByLabel('Evidence chain only').check();
	await expect(canvas.locator('.svelte-flow__edge')).toHaveCount(5);
	await expect(node('Power and porosity.pdf')).toHaveCount(0);
	await page.getByRole('combobox', { name: 'Node type' }).selectOption('table');
	await expect(page.getByText('The selected node is outside the current filter.')).toBeVisible();
	await page.getByRole('status').getByRole('button', { name: 'Clear filters' }).click();
	await expect(node('Lower porosity at 200 W')).toHaveAttribute('aria-pressed', 'true');
	await page.getByRole('searchbox').fill('Table 2');
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(9);
	await page.setViewportSize({ width: 390, height: 844 });
	await expect(details.getByText('Single alloy')).toBeVisible();
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
	expect(errors).toEqual([]);
});

test('shows counts before selection and opens only the branch whose number was pressed', async ({
	page
}) => {
	const requests = await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const canvas = page.locator('.svelte-flow');
	const paper = branch(page, 'paper');
	const objective = branch(page, 'objective');
	await expect(branch(page, 'root')).toHaveText('2');
	await branch(page, 'root').click();
	await expect(paper).toHaveText('2');
	await expect(objective).toHaveText('1');
	await expect(canvas.locator('.svelte-flow__node[aria-pressed="true"]')).toHaveAttribute(
		'data-id',
		'root'
	);
	await expect(canvas.locator('.node-card__count, .branch-toggle .lucide-plus')).toHaveCount(0);
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(3);
	await expect(canvas.locator('.svelte-flow__edge')).toHaveCount(2);
	expect(requests.filter((r) => r.searchParams.get('depth') === '2')).toHaveLength(1);
	expect(
		requests.filter((r) => r.pathname.endsWith('/paper') || r.pathname.endsWith('/objective'))
	).toHaveLength(0);
	await paper.click();
	await expect(paper.locator('.lucide-minus')).toBeVisible();
	await expect(objective).toHaveText('1');
	await expect(branch(page, 'section')).toHaveText('1');
	await expect(branch(page, 'experiment')).toHaveText('3');
	await page.setViewportSize({ width: 1280, height: 844 });
	await expect(branch(page, 'section')).toBeInViewport({ ratio: 1 });
	const parent = (await paper.boundingBox())!;
	expect((await branch(page, 'section').boundingBox())!.x).toBeGreaterThanOrEqual(
		parent.x + parent.width
	);
	await expect(canvas.getByRole('button', { name: 'Results', exact: true })).toBeVisible();
	await expect(canvas.locator('.svelte-flow__node[data-id="finding"]')).toHaveCount(0);
	await expect(page.locator('aside h2')).toHaveText('Power and porosity.pdf');
	await objective.press('Enter');
	await expect(objective).toHaveAttribute('aria-expanded', 'true');
	await expect(paper).toHaveAttribute('aria-expanded', 'true');
	await paper.click();
	await expect(paper).toHaveText('2');
	await expect(objective).toHaveAttribute('aria-expanded', 'true');
	await expect(canvas.locator('.svelte-flow__node[data-id="finding"]')).toHaveCount(1);
	await expect(canvas.locator('.svelte-flow__node[data-id="section"]')).toHaveCount(0);
});

test('a missing count does not block other branches or a later selection', async ({ page }) => {
	await mockGraph(page);
	await page.route(`**${graph}?*`, (route) =>
		route.fulfill({
			json: {
				code: 200,
				message: 'OK',
				meta: null,
				data: {
					root_node_id: 'root',
					nodes: [nodes[0]],
					edges: [],
					next_cursor: null,
					truncated: true
				}
			}
		})
	);
	await page.route(`**${graph}/nodes/paper`, (route) => route.abort(), { times: 1 });
	await page.goto('/workspaces/lab/graph');
	await branch(page, 'root').click();
	await expect(branch(page, 'objective')).toHaveText('1');
	await expect(branch(page, 'paper')).toHaveCount(0);
	await page.locator('.svelte-flow__node[data-id="paper"]').click();
	await expect(branch(page, 'paper')).toHaveText('2');
});

test('uses full counts when the two-hop read is truncated and keeps them across folds', async ({
	page
}) => {
	const requests = await mockGraph(page);
	let batches = 0;
	await page.route(`**${graph}?*`, (route) => {
		batches++;
		return route.fulfill({
			json: {
				code: 200,
				message: 'OK',
				meta: null,
				data: {
					root_node_id: 'root',
					nodes: nodes.slice(0, 2),
					edges: [edges[0]],
					next_cursor: null,
					truncated: true
				}
			}
		});
	});
	await page.goto('/workspaces/lab/graph');
	const root = branch(page, 'root');
	await root.click();
	await expect(branch(page, 'paper')).toHaveText('2');
	await expect(branch(page, 'objective')).toHaveText('1');
	const before = requests.length;
	await root.click();
	await expect(branch(page, 'paper')).toHaveCount(0);
	await root.click();
	await expect(branch(page, 'paper')).toHaveText('2');
	expect(batches).toBe(1);
	expect(requests.length).toBe(before);
});

test('toggles the selected branch in place after the last page without another read', async ({
	page
}) => {
	const requests = await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const canvas = page.locator('.svelte-flow');
	const root = canvas.locator('.svelte-flow__node[data-id="root"]');
	const toggle = branch(page, 'root');
	const panel = page.locator('aside');
	await expect(toggle).toHaveText('2');
	await expect(toggle).toHaveAccessibleName(/Expand neighbors.*LPBF 316L/);
	await expect(toggle).toHaveAccessibleDescription(/Direct connections.*2/);
	await expect(toggle).toHaveAttribute('aria-expanded', 'false');
	await toggle.press('Enter');
	await expect(toggle).toHaveAccessibleName(/Collapse branch.*LPBF 316L/);
	await expect(toggle.locator('.lucide-minus')).toBeVisible();
	await expect(toggle).toHaveAttribute('aria-expanded', 'true');
	await expect(toggle).toBeFocused();
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(3);
	await page.keyboard.press('Space');
	await expect(toggle).toHaveAccessibleName(/Reopen branch.*LPBF 316L/);
	await expect(toggle).toHaveText('2');
	await expect(toggle).toHaveAttribute('aria-expanded', 'false');
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(1);
	await expect(root).toHaveAttribute('aria-pressed', 'true');
	await panel.getByRole('button', { name: 'Reopen branch' }).click();
	await expect(toggle).toHaveAttribute('aria-expanded', 'true');
	await root.dblclick();
	await expect(panel.getByRole('button', { name: 'Reopen branch' })).toBeVisible();
	await toggle.click();
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(3);
	expect(requests.filter((r) => r.pathname.endsWith('/neighbors'))).toHaveLength(1);
});

test('hides the branch control for an empty workspace or a paper with only a return link', async ({
	page
}) => {
	const requests = await mockGraph(page);
	await page.route(`**${graph}/nodes/paper`, (route) =>
		route.fulfill({
			json: {
				code: 200,
				message: 'OK',
				meta: null,
				data: {
					node: nodes[1],
					attribute_items: [],
					relation_counts: { contains_document: 1 },
					relations: { contains_document: [nodes[0]] }
				}
			}
		})
	);
	await page.goto('/workspaces/lab/graph');
	const canvas = page.locator('.svelte-flow');
	const panel = page.locator('aside');
	await canvas.getByRole('button', { name: 'Expand neighbors' }).click();
	await canvas.locator('[data-id="paper"].svelte-flow__node').dblclick();
	await expect(panel.getByRole('button', { name: 'LPBF 316L' })).toBeVisible();
	await expect(branch(page, 'paper')).toHaveCount(0);
	await expect(panel.getByRole('button', { name: 'Expand neighbors' })).toHaveCount(0);
	expect(requests.filter((r) => r.pathname.endsWith('/neighbors'))).toHaveLength(1);
	await page.route(`**${graph}/nodes/root`, (route) =>
		route.fulfill({
			json: {
				code: 200,
				message: 'OK',
				meta: null,
				data: { node: nodes[0], attribute_items: [], relation_counts: {}, relations: {} }
			}
		})
	);
	await page.getByRole('button', { name: 'Refresh graph' }).click();
	await expect(panel).toContainText('This node has no relationships.');
	await expect(canvas.locator('.svelte-flow__node-toolbar, .node-card__count')).toHaveCount(0);
	await expect(panel.getByRole('button', { name: 'Expand neighbors' })).toHaveCount(0);
});

test('never turns a return link into an empty branch when filtering a paper', async ({ page }) => {
	const requests = await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const canvas = page.locator('.svelte-flow');
	const panel = page.locator('aside');
	const toggle = branch(page, 'paper');
	await canvas.getByRole('button', { name: 'Expand neighbors' }).click();
	await canvas.getByRole('button', { name: 'Power and porosity.pdf', exact: true }).click();
	await expect(toggle).toHaveText('2');
	await panel.getByText('Expansion options').click();
	const relation = panel.getByRole('combobox', { name: 'Relationship' });
	await relation.selectOption('contains_document');
	await expect(toggle).toHaveCount(0);
	await expect(panel.getByRole('button', { name: 'Expand neighbors' })).toHaveCount(0);
	expect(requests.filter((r) => r.pathname.endsWith('/neighbors'))).toHaveLength(1);
	await relation.selectOption('');
	await panel.getByRole('combobox', { name: 'Direction' }).selectOption('in');
	await toggle.click();
	await expect(panel.getByRole('status')).toContainText('No neighbors match');
	await expect(toggle).toHaveCount(0);
	await expect(panel.getByRole('button', { name: 'Collapse branch' })).toHaveCount(0);
	await panel.getByRole('combobox', { name: 'Direction' }).selectOption('both');
	await expect(toggle).toHaveAccessibleName(/Expand neighbors.*Power and porosity/);
	await toggle.click();
	await expect(toggle).toHaveAccessibleName(/Collapse branch.*Power and porosity/);
	await expect(canvas.getByRole('button', { name: 'Results', exact: true })).toBeVisible();
});

test('keeps continuation tied to expansion inputs and restarts after a stale cursor', async ({
	page
}) => {
	await mockGraph(page);
	const cursors: (string | null)[] = [];
	await page.route(`**${graph}/nodes/root/neighbors*`, (route) => {
		const query = new URL(route.request().url()).searchParams;
		cursors.push(query.get('cursor'));
		if (query.has('cursor'))
			return route.fulfill({
				json: {
					code: 200100,
					message: 'Invalid cursor',
					data: { code: 'invalid_graph_cursor' },
					meta: null
				}
			});
		if (cursors.length > 1) return route.fallback();
		return route.fulfill({
			json: {
				code: 200,
				message: 'OK',
				meta: null,
				data: {
					root_node_id: 'root',
					nodes: nodes.slice(0, 2),
					edges: [edges[0]],
					next_cursor: 'next',
					truncated: false
				}
			}
		});
	});
	await page.goto('/workspaces/lab/graph');
	const details = page.getByRole('complementary', { name: 'Node detail' });
	await details.getByRole('button', { name: 'Expand neighbors' }).click();
	const direction = page.getByRole('combobox', { name: 'Direction' });
	await details.getByText('Expansion options').click();
	await expect(details.getByRole('button', { name: 'Load more' })).toBeVisible();
	await direction.selectOption('in');
	await expect(details.getByRole('button', { name: 'Expand neighbors' })).toBeVisible();
	await direction.selectOption('both');
	await page.getByRole('combobox', { name: 'Node type' }).selectOption('document');
	await details.getByRole('button', { name: 'Load more' }).click();
	await expect(page.getByRole('alert')).toContainText('The neighborhood has changed');
	await expect(
		page
			.locator('.svelte-flow')
			.getByRole('button', { name: 'Power and porosity.pdf', exact: true })
	).toBeVisible();
	await details.getByRole('button', { name: 'Restart expansion' }).click();
	await page.getByRole('combobox', { name: 'Node type' }).selectOption('');
	await expect(
		page
			.locator('.svelte-flow')
			.getByRole('button', { name: 'How does power affect porosity?', exact: true })
	).toBeVisible();
	expect(cursors).toEqual([null, 'next', null]);
});

test('cancels pending detail and expansion reads when the selection changes', async ({ page }) => {
	await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const expand = page.locator('aside').getByRole('button', { name: 'Expand neighbors' });
	await expand.click();
	const paper = `${graph}/nodes/paper`;
	const pending = new Set<string>();
	await page.route(`**${paper}**`, async (route) => {
		const path = new URL(route.request().url()).pathname;
		if (pending.has(path)) return route.fallback();
		pending.add(path);
		await route.request().response();
	});
	const cancelled = new Set<string>();
	page.on('requestfailed', (request) => cancelled.add(new URL(request.url()).pathname));
	const canvas = page.locator('.svelte-flow');
	const document = canvas.getByRole('button', { name: 'Power and porosity.pdf', exact: true });
	const objective = canvas.getByRole('button', {
		name: 'How does power affect porosity?',
		exact: true
	});
	await document.dblclick();
	await expect.poll(() => [...pending]).toEqual([paper]);
	await expect(branch(page, 'paper')).toHaveAttribute('aria-busy', 'true');
	await branch(page, 'paper').press('Enter');
	await expect(branch(page, 'paper')).toHaveAttribute('aria-busy', 'true');
	await objective.click();
	await expect.poll(() => [...cancelled]).toEqual([paper]);
	await expect(branch(page, 'objective')).toHaveText('1');
	await document.click();
	await expand.click();
	await expect.poll(() => pending.size).toBe(2);
	await expect(branch(page, 'paper')).toBeDisabled();
	await objective.click();
	await expect(page.locator('aside dt').filter({ hasText: 'Published findings' })).toBeVisible();
	await expect.poll(() => [...cancelled].sort()).toEqual([paper, `${paper}/neighbors`]);
	await expand.click();
	await expect(
		page
			.locator('.svelte-flow')
			.getByRole('button', { name: 'Lower porosity at 200 W', exact: true })
	).toBeVisible();
	await expect(page.getByRole('button', { name: 'Results' })).toHaveCount(0);
});

test('V3: browse 22 neighbors in groups without losing the anchor or rereading pages', async ({
	page
}) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	const sections = Array.from({ length: 22 }, (_, i) => ({
		id: `section-${i}`,
		name: `Results ${i + 1}`,
		kind: i === 1 ? 'paragraph' : 'section',
		state: null
	}));
	const sectionEdges = sections.map(({ id, kind }) => ({
		...edges[1],
		kind: `contains_${kind}`,
		id: `edge-${id}`,
		target: id
	}));
	const tables = [0, 15, 15, 20].map((section, i) => ({
		...edges[2],
		id: `t-${i}`,
		source: `section-${section}`,
		target: `table-${i}`
	}));
	const requests = await mockGraph(page, {
		nodes: [
			nodes[0],
			nodes[1],
			nodes[4],
			...sections,
			...tables.map(({ target }) => ({ ...nodes[3], id: target }))
		],
		edges: [edges[0], edges[3], ...sectionEdges, ...tables]
	});
	const batches = () => requests.filter((r) => r.searchParams.get('depth') === '2').length;
	let paperReads = 0;
	await page.route(`**${graph}/nodes/paper/neighbors*`, (route) => {
		paperReads++;
		const more = new URL(route.request().url()).searchParams.get('cursor') === 'next';
		const chunk = more ? sections.slice(20) : sections.slice(0, 20);
		return route.fulfill({
			json: {
				code: 200,
				message: 'OK',
				meta: null,
				data: {
					root_node_id: 'paper',
					nodes: [nodes[1], ...chunk],
					edges: more ? sectionEdges.slice(20) : sectionEdges.slice(0, 20),
					next_cursor: more ? null : 'next',
					truncated: false
				}
			}
		});
	});
	await page.goto('/workspaces/lab/graph');
	const canvas = page.getByRole('region', { name: 'Interactive workspace evidence graph' });
	const paper = canvas.getByRole('button', { name: 'Power and porosity.pdf', exact: true });
	const paperWidth = () => paper.evaluate((node) => node.getBoundingClientRect().width);
	await canvas.getByRole('button', { name: 'Expand neighbors' }).click();
	await expect(paper).toBeInViewport({ ratio: 1 });
	await expect(branch(page, 'paper')).toHaveText('22');
	await expect(branch(page, 'objective')).toHaveCount(0);
	const initial = await paperWidth();
	await canvas.getByRole('button', { name: 'Zoom in' }).click();
	await expect.poll(paperWidth).toBeGreaterThan(initial);
	const zoomed = await paperWidth();
	await paper.dblclick();
	await expect(branch(page, 'paper')).toHaveAccessibleDescription(/Direct connections.*22/);
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(8);
	await expect(canvas.getByRole('button', { name: 'Results 1', exact: true })).toBeInViewport({
		ratio: 1
	});
	await expect(branch(page, 'section-0')).toHaveText('1');
	await expect(branch(page, 'section-1')).toHaveCount(0);
	expect(batches()).toBe(2);
	await expect(paper).toHaveAttribute('aria-pressed', 'true');
	await expect(paper).toBeInViewport({ ratio: 1 });
	const direct = canvas.locator('[data-id="edge-section-1"] .svelte-flow__edge-path');
	await expect(direct).toBeVisible();
	const crossesSection = await direct.evaluate((element: SVGPathElement) => {
		const section = document.querySelector('.svelte-flow__node[data-id="section-0"]')!;
		const box = section.getBoundingClientRect();
		const matrix = element.getScreenCTM()!;
		const length = element.getTotalLength();
		for (let d = 0; d < length; d++) {
			const { x, y } = element.getPointAtLength(d).matrixTransform(matrix);
			if (x > box.left && x < box.right && y > box.top && y < box.bottom) return true;
		}
		return false;
	});
	expect(crossesSection).toBe(false);
	const aside = page.locator('aside');
	await branch(page, 'paper').click();
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(3);
	await expect(branch(page, 'paper')).toHaveText('22');
	await branch(page, 'paper').click();
	await expect(canvas.getByRole('button', { name: 'Results 1', exact: true })).toBeVisible();
	expect(paperReads).toBe(1);
	await paper.click({ trial: true });
	const anchor = await paper.boundingBox();
	await aside.getByRole('button', { name: 'Load more' }).click();
	await expect(canvas.getByRole('button', { name: 'Results 21', exact: true })).toBeInViewport({
		ratio: 1
	});
	await expect(branch(page, 'section-20')).toHaveText('1');
	await expect(branch(page, 'section-0')).toHaveCount(0);
	await expect(branch(page, 'paper')).toHaveAccessibleDescription(/Direct connections.*22/);
	await expect(paper).toBeInViewport({ ratio: 1 });
	await paper.click({ trial: true });
	expect(await paper.boundingBox()).toEqual(anchor);
	await aside.getByRole('button', { name: 'Previous group' }).click();
	await expect(canvas.getByRole('button', { name: 'Results 20' })).toBeVisible();
	await expect(branch(page, 'section-15')).toHaveText('2');
	await expect(branch(page, 'section-20')).toHaveCount(0);
	await aside.getByRole('button', { name: 'Collapse branch' }).click();
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(3);
	await aside.getByRole('button', { name: 'Reopen branch' }).click();
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(8);
	await expect(branch(page, 'section-15')).toHaveText('2');
	expect(batches()).toBe(2);
	const top = await paper.evaluate((node) => node.getBoundingClientRect().top);
	await canvas.hover();
	await page.mouse.wheel(0, -180);
	await expect
		.poll(() => paper.evaluate((node) => node.getBoundingClientRect().top))
		.toBeGreaterThan(top + 100);
	expect(await paperWidth()).toBeCloseTo(zoomed, 1);
	await canvas.getByRole('button', { name: 'Fit to view' }).click();
	await expect(canvas.getByRole('button', { name: 'Results 20' })).toBeInViewport();
	await canvas.getByRole('button', { name: 'Center selected node at 100%' }).click();
	await expect.poll(paperWidth).toBeCloseTo(initial, 1);
	await expect(paper).toBeInViewport({ ratio: 1 });
	expect(paperReads).toBe(2);
});

test('V3: folding one path keeps the same table reachable from a measurement', async ({ page }) => {
	await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const node = (id: string) => page.locator(`.svelte-flow__node[data-id="${id}"]`);
	for (const id of ['root', 'paper', 'section', 'experiment', 'low']) {
		await node(id).press('Enter');
		await page.locator('aside').getByRole('button', { name: 'Expand neighbors' }).click();
		await expect(
			page.locator('aside').getByRole('button', { name: 'Collapse branch' })
		).toBeVisible();
	}
	await node('section').press('Enter');
	await page.locator('aside').getByRole('button', { name: 'Collapse branch' }).click();
	await expect(node('table')).toHaveCount(1);
	await expect(page.locator('.svelte-flow__edge[data-id="a"]')).toHaveCount(1);
	await node('low').press('Enter');
	await page.locator('aside').getByRole('button', { name: 'Collapse branch' }).click();
	await expect(node('table')).toHaveCount(0);
});

test('cycles visible matches locally and reads detail only on confirmation', async ({ page }) => {
	const requests = await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const scene = page.locator('.svelte-flow');
	const root = scene.getByRole('button', { name: 'LPBF 316L', exact: true });
	await root.dblclick();
	const paper = scene.getByRole('button', { name: 'Power and porosity.pdf', exact: true });
	const objective = scene.getByRole('button', {
		name: 'How does power affect porosity?',
		exact: true
	});
	await expect(paper).toBeVisible();
	await expect(branch(page, 'paper')).toHaveText('2');
	const before = requests.length;
	const search = page.getByRole('searchbox');
	await search.fill('POWER');
	await expect(paper).toHaveAttribute('data-match', 'yes');
	await search.press('ArrowDown');
	await expect(objective).toHaveAttribute('data-match', 'yes');
	await page.getByRole('button', { name: 'Next match' }).click();
	await expect(paper).toHaveAttribute('data-match', 'yes');
	await page.getByRole('button', { name: 'Previous match' }).click();
	await expect(objective).toHaveAttribute('data-match', 'yes');
	await expect(root).toHaveAttribute('aria-pressed', 'true');
	expect(requests.length).toBe(before);
	await search.press('Enter');
	await expect(page.locator('aside dt').filter({ hasText: 'Published findings' })).toBeVisible();
	await expect(objective).toHaveAttribute('aria-pressed', 'true');
	await page.getByRole('combobox', { name: 'Node type' }).selectOption('document');
	await expect(paper).toHaveAttribute('data-match', 'yes');
	await expect(page.getByRole('button', { name: 'Next match' })).toHaveCount(0);
	await search.fill('not present');
	await expect(page.getByText('No visible nodes match this search.')).toBeVisible();
	await search.press('Escape');
	await expect(search).toHaveValue('');
	expect(requests.slice(before).map((r) => r.pathname)).toEqual([`${graph}/nodes/objective`]);
});

test('V1: reuse a recent paper but revalidate when returning or refreshing', async ({ page }) => {
	const requests = await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const canvas = page.locator('.svelte-flow');
	const paper = canvas.locator('[data-id="paper"].svelte-flow__node');
	const reads = () => requests.filter((r) => r.pathname === `${graph}/nodes/paper`).length;
	await canvas.getByRole('button', { name: 'Expand neighbors' }).click();
	await paper.click();
	await expect(page.locator('aside')).toContainText('Section hierarchy');
	await canvas.locator('.svelte-flow__node[data-id="root"]').click();
	await paper.click();
	await expect(page.locator('aside')).toContainText('Section hierarchy');
	expect(reads()).toBe(1);
	await canvas.getByRole('button', { name: 'Zoom in' }).click();
	await expect
		.poll(() => paper.evaluate((n) => n.getBoundingClientRect().width))
		.toBeGreaterThan(230);
	const before = await canvas.locator('.svelte-flow__viewport').getAttribute('style');
	await page
		.getByRole('navigation', { name: 'Workspace navigation' })
		.getByRole('link', { name: 'Objectives' })
		.click();
	await page.waitForURL('**/objectives');
	await page.goBack();
	await expect(paper).toHaveAttribute('aria-pressed', 'true');
	await expect(page.locator('aside')).toContainText('Section hierarchy');
	await expect(canvas.locator('.svelte-flow__viewport')).toHaveAttribute('style', before!);
	await expect(branch(page, 'root')).toHaveAccessibleDescription(/Direct connections.*2/);
	await canvas.getByRole('button', { name: 'Center selected node at 100%' }).click();
	await expect(branch(page, 'objective')).toHaveText('1');
	await expect(branch(page, 'paper')).toHaveText('2');
	expect(reads()).toBe(2);
	await page.getByRole('button', { name: 'Refresh graph' }).click();
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(1);
	await canvas.getByRole('button', { name: 'Expand neighbors' }).click();
	await paper.click();
	await expect.poll(reads).toBe(3);
});

test('V1: reject a stale selection and discard the graph on lost access', async ({ page }) => {
	await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const canvas = page.locator('.svelte-flow');
	const reject = (id: string, code: string) =>
		page.route(`**${graph}/nodes/${id}`, (r) =>
			r.fulfill({ json: { code: 200100, message: 'Missing', data: { code }, meta: null } })
		);
	await reject('paper', 'graph_node_not_found');
	await canvas.getByRole('button', { name: 'Expand neighbors' }).click();
	await canvas.locator('.svelte-flow__node[data-id="paper"]').click();
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(1);
	await reject('objective', 'workspace_not_found');
	await canvas.getByRole('button', { name: 'Expand neighbors' }).click();
	await canvas.locator('.svelte-flow__node[data-id="objective"]').click();
	await expect(page.getByRole('alert')).toBeVisible();
	await expect(canvas).toHaveCount(0);
});

test('V2: changing the match and selection keeps edge geometry', async ({ page, browserName }) => {
	test.skip(browserName !== 'chromium', 'Chromium profiler');
	const requests = await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const canvas = page.locator('.svelte-flow');
	const probe = await page.context().newCDPSession(page);
	await probe.send('Profiler.enable');
	await probe.send('Profiler.startPreciseCoverage', { callCount: true, detailed: true });
	async function paths() {
		const { result } = await probe.send('Profiler.takePreciseCoverage');
		return result
			.flatMap((s) => s.functions)
			.filter((f) => f.functionName === 'getSmoothStepPath')
			.reduce((n, f) => n + f.ranges[0].count, 0);
	}
	await canvas.getByRole('button', { name: 'Expand neighbors' }).click();
	await expect(canvas.locator('.svelte-flow__edge-path')).toHaveCount(2);
	await expect(branch(page, 'paper')).toHaveText('2');
	const initial = await paths();
	const before = requests.length;
	const search = page.getByRole('searchbox');
	await search.fill('power');
	await search.press('ArrowDown');
	await expect(canvas.locator('[data-match="yes"]')).toHaveAttribute('data-id', 'objective');
	expect(requests.length).toBe(before);
	await search.press('Enter');
	await expect(canvas.locator('[aria-pressed="true"]')).toHaveAttribute('data-id', 'objective');
	await expect(canvas.locator('[data-adjacent="yes"]')).toHaveCount(1);
	const repeated = await paths();
	await probe.detach();
	if (process.env.GRAPH_PROFILE === '1') expect(initial).toBeGreaterThan(0);
	expect(repeated).toBe(0);
});

test('V4: navigate from a preview with a real edge and move back and forward', async ({ page }) => {
	const requests = await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const panel = page.locator('aside');
	const title = panel.locator('h2');
	await expect(panel.getByRole('combobox')).toHaveCount(0);
	await panel.getByRole('button', { name: 'Power and porosity.pdf' }).press('Enter');
	await expect(title).toHaveText('Power and porosity.pdf');
	await expect(title).toBeFocused();
	await expect(page.locator('.svelte-flow__edge[data-id="p"]')).toHaveCount(1);
	const query = requests.find((r) => r.pathname.endsWith('/root/neighbors'))!.searchParams;
	expect(query.get('edge_types')).toBe('contains_document');
	expect(query.get('direction')).toBe('both');
	await panel.getByRole('button', { name: 'Results' }).click();
	await expect(title).toHaveText('Results');
	await expect(panel.locator('dt').filter({ hasText: 'Section hierarchy' })).toBeVisible();
	const before = requests.filter((url) => url.pathname.endsWith('/neighbors')).length;
	await panel.getByRole('button', { name: 'Power and porosity.pdf' }).click();
	await expect(title).toHaveText('Power and porosity.pdf');
	expect(requests.filter((url) => url.pathname.endsWith('/neighbors'))).toHaveLength(before);
	await panel.getByRole('button', { name: 'Previous node' }).click();
	await expect(title).toHaveText('Results');
	await panel.getByRole('button', { name: 'Previous node' }).click();
	await expect(title).toHaveText('Power and porosity.pdf');
	await panel.getByRole('button', { name: 'Next node' }).click();
	await expect(title).toHaveText('Results');
	await panel.getByRole('button', { name: 'Previous node' }).click();
	await panel.getByRole('button', { name: 'Laser power series' }).click();
	await expect(title).toHaveText('Laser power series');
	await expect(panel.getByRole('button', { name: 'Next node' })).toBeDisabled();
});

test('V4: a stale summary cannot create an edge', async ({ page }) => {
	await mockGraph(page);
	await page.route(`**${graph}/nodes/root/neighbors*`, (r) =>
		r.fulfill({
			json: {
				code: 200,
				message: 'OK',
				meta: null,
				data: {
					root_node_id: 'root',
					nodes: [nodes[0]],
					edges: [],
					next_cursor: null,
					truncated: false
				}
			}
		})
	);
	await page.goto('/workspaces/lab/graph');
	await page.locator('aside').getByRole('button', { name: 'Power and porosity.pdf' }).click();
	await expect(page.getByRole('alert')).toContainText('relationship changed');
	await expect(page.locator('aside h2')).toHaveText('LPBF 316L');
	await expect(page.locator('.svelte-flow__edge')).toHaveCount(0);
});

test('returns to the original neighbor group after following a preview', async ({ page }) => {
	await mockGraph(page);
	const chapters = Array.from({ length: 20 }, (_, i) => ({
		...nodes[2],
		id: i ? `section-${i}` : 'section',
		name: i ? `Chapter ${i + 1}` : 'Results'
	}));
	let reads = 0;
	await page.route(`**${graph}/nodes/paper/neighbors*`, (route) => {
		reads++;
		return route.fulfill({
			json: {
				code: 200,
				message: 'OK',
				meta: null,
				data: {
					root_node_id: 'paper',
					nodes: [nodes[1], ...chapters],
					edges: chapters.map(({ id }) => ({ ...edges[1], id: `edge-${id}`, target: id })),
					next_cursor: null,
					truncated: false
				}
			}
		});
	});
	await page.goto('/workspaces/lab/graph');
	const panel = page.locator('aside');
	const click = (name: string) => panel.getByRole('button', { name, exact: true }).click();
	await click('Power and porosity.pdf');
	await click('Expand neighbors');
	for (let i = 0; i < 3; ++i) await click('Next group');
	await expect(panel.locator('.branch-tools')).toContainText('4 / 4');
	await click('Results');
	await expect(panel.locator('h2')).toHaveText('Results');
	await click('Previous node');
	await expect(panel.locator('.branch-tools')).toContainText('4 / 4');
	await expect(page.locator('.svelte-flow').getByText('Chapter 20')).toBeVisible();
	await click('Next node');
	await expect(page.locator('.svelte-flow__node[aria-pressed="true"]')).toHaveText(/Results/);
	expect(reads).toBe(1);
});

test('V5: only the arriving branch moves; hover and interruption do not read neighbors', async ({
	page
}) => {
	await page.emulateMedia({ reducedMotion: 'no-preference' });
	const requests = await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const canvas = page.locator('.svelte-flow');
	const node = (id: string) => canvas.locator(`.svelte-flow__node[data-id="${id}"]`);
	await canvas.getByRole('button', { name: 'Expand neighbors' }).click();
	await page.waitForFunction(() => document.getAnimations().some((a) => a.id === 'graph-link'));
	const moving = await page.evaluate(() =>
		document
			.getAnimations()
			.filter((a) => a.id.startsWith('graph-'))
			.map((a) => [
				a.id,
				(a.effect as KeyframeEffect).target?.closest('[data-id]')?.getAttribute('data-id')
			])
	);
	expect(moving).toContainEqual(['graph-arrival', 'paper']);
	expect(moving).toContainEqual(['graph-link', 'p']);
	expect(moving).not.toContainEqual(['graph-arrival', 'root']);
	await node('paper').press('Enter');
	await expect(page.locator('aside h2')).toHaveText('Power and porosity.pdf');
	await expect(page.locator('aside dt').first()).toBeVisible();
	const count = requests.length;
	await node('paper').hover();
	await expect(canvas.locator('[data-trace="yes"]')).toHaveAttribute('data-id', 'p');
	await expect(node('objective')).toHaveAttribute('data-muted', 'yes');
	await page.mouse.move(1, 1);
	await expect(canvas.locator('[data-trace="yes"]')).toHaveCount(0);
	expect(requests.length).toBe(count);
	await branch(page, 'paper').click();
	await page.waitForFunction(() => document.getAnimations().some((a) => a.id === 'graph-arrival'));
	await page.locator('aside').getByRole('button', { name: 'Collapse branch' }).click();
	await expect(node('section')).toHaveCount(0);
	await expect(node('paper')).toHaveAttribute('aria-pressed', 'true');
});

test('starts a branch on its first visible frame and lets a drag interrupt it', async ({
	page
}) => {
	await page.emulateMedia({ reducedMotion: 'no-preference' });
	await mockGraph(page);
	await page.goto('/workspaces/lab/graph');
	const canvas = page.locator('.svelte-flow');
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(1);
	const firstFrame = page.waitForFunction(() => {
		const card = document.querySelector('.svelte-flow__node[data-id="paper"] .node-card');
		if (!card || getComputedStyle(card).visibility === 'hidden') return;
		const opacity = Number(getComputedStyle(card).opacity);
		// A paused arrival can only disappear through cancellation, not a slow test run.
		const arrival = card.getAnimations().find((a) => a.id === 'graph-arrival');
		arrival?.pause();
		return { opacity, state: arrival?.playState };
	});
	await canvas.getByRole('button', { name: 'Expand neighbors' }).click();
	const sample = await (await firstFrame).jsonValue();
	expect(sample.opacity).toBeCloseTo(0.35);
	expect(sample.state).toBe('paused');
	const box = (await canvas.boundingBox())!;
	await page.mouse.move(box.x + 40, box.y + 40);
	await page.mouse.down();
	const root = canvas.locator('.svelte-flow__node[data-id="root"]');
	const start = (await root.boundingBox())!;
	await page.mouse.move(box.x + 90, box.y + 60);
	await page.mouse.up();
	expect((await root.boundingBox())!.x - start.x).toBeCloseTo(50);
	expect(
		await page.evaluate(() => document.getAnimations().some((a) => a.id.startsWith('graph-')))
	).toBe(false);
	await expect(canvas.locator('.svelte-flow__node')).toHaveCount(3);
});

test.describe('touch canvas', () => {
	test.use({
		hasTouch: true,
		viewport: { width: 390, height: 844 },
		contextOptions: { reducedMotion: 'reduce' }
	});
	test('opens a branch on the canvas without losing the selected paper', async ({ page }) => {
		await mockGraph(page);
		await page.goto('/workspaces/lab/graph');
		expect(await page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches)).toBe(
			true
		);
		const canvas = page.getByRole('region', { name: 'Interactive workspace evidence graph' });
		await branch(page, 'root').tap();
		const paper = canvas.getByRole('button', { name: 'Power and porosity.pdf', exact: true });
		await expect(paper).toBeInViewport({ ratio: 1 });
		expect(
			await page.evaluate(() => document.getAnimations().some((a) => a.id.startsWith('graph-')))
		).toBe(false);
		await expect(paper).toHaveAttribute('aria-pressed', 'false');
		const toggle = branch(page, 'paper');
		await expect(toggle).toHaveText('2');
		await toggle.tap();
		const section = canvas.getByRole('button', { name: 'Results', exact: true });
		await expect(section).toBeInViewport({ ratio: 1 });
		const sectionToggle = branch(page, 'section');
		await expect(sectionToggle).toHaveText('1');
		const paperButton = (await toggle.boundingBox())!;
		expect(paperButton.width).toBeGreaterThanOrEqual(44);
		expect((await sectionToggle.boundingBox())!.y).toBeGreaterThanOrEqual(
			paperButton.y + paperButton.height
		);
		await toggle.tap();
		await expect(section).toHaveCount(0);
		await expect(toggle).toHaveText('2');
		await toggle.tap();
		await expect(section).toBeInViewport({ ratio: 1 });
		await expect(paper).toHaveAttribute('aria-pressed', 'true');
		expect(await paper.evaluate((node) => node.getBoundingClientRect().width)).toBeGreaterThan(200);
		await expect(page.locator('aside')).toContainText('Power and porosity.pdf');
		await page.locator('aside').evaluate((element) => element.scrollIntoView());
		await page.getByRole('button', { name: 'Locate on canvas' }).tap();
		await expect(canvas).toBeInViewport({ ratio: 1 });
		await expect(paper).toBeInViewport({ ratio: 1 });
		const controls = canvas.locator('.svelte-flow__controls');
		const bounds = (await section.boundingBox())!;
		expect((await controls.boundingBox())!.y).toBeGreaterThanOrEqual(bounds.y + bounds.height);
		await controls.getByRole('button', { name: 'Zoom in' }).tap();
		await expect.poll(async () => (await paper.boundingBox())!.width).toBeGreaterThan(220);
	});
});

test('expires paper details without extending their lifetime on a cache hit', async ({ page }) => {
	const requests = await mockGraph(page);
	const start = Date.UTC(2026, 0, 1);
	await page.clock.setFixedTime(start);
	await page.goto('/workspaces/lab/graph');
	const canvas = page.locator('.svelte-flow');
	await canvas.getByRole('button', { name: 'Expand neighbors' }).click();
	const paper = canvas.locator('.svelte-flow__node[data-id="paper"]');
	const root = canvas.locator('.svelte-flow__node[data-id="root"]');
	for (const [elapsed, count] of [
		[0, 1],
		[14_999, 1],
		[15_000, 2]
	]) {
		await page.clock.setFixedTime(start + elapsed);
		await paper.click();
		await expect(page.locator('aside')).toContainText('Section hierarchy');
		expect(requests.filter((r) => r.pathname === `${graph}/nodes/paper`)).toHaveLength(count);
		await root.click();
		await expect(page.locator('aside')).toContainText('Workspace objectives');
	}
});
