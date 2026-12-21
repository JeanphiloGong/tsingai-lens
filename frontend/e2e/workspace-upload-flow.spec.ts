import { expect, test, type Page } from '@playwright/test';

const workspaceId = 'col_upload';
const readyDocumentIds = ['doc_ready_1', 'doc_ready_2'];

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

function document(documentId: string, status: string, filename: string) {
	const ready = status === 'ready';
	return {
		document_id: documentId,
		filename: filename,
		storage_key: `${workspaceId}/input/${documentId}`,
		sha256: documentId.padEnd(64, 'a').slice(0, 64),
		media_type: 'application/pdf',
		status,
		size_bytes: 2048,
		created_at: '2026-08-27T00:00:00Z',
		updated_at: '2026-08-27T00:01:00Z',
		parser_version: ready ? 'source-runtime.v1' : null,
		document_analysis_version: ready ? 'document_profile.v2' : null,
		source_fingerprint: ready ? `source-${documentId}` : null,
		profile_fingerprint: ready ? `profile-${documentId}` : null,
		preparation_fingerprint: ready ? `fingerprint-${documentId}` : null
	};
}

function preparationState(documentId: string, status: 'processing' | 'failed' | 'ready') {
	return {
		workspace_id: workspaceId,
		document_id: documentId,
		status,
		current_stage: status === 'processing' ? 'source_parsing' : 'ready',
		progress_percent: status === 'processing' ? 42 : 100,
		progress_detail: status === 'processing' ? { message: 'Parsing this paper.' } : {},
		errors: status === 'failed' ? ['The PDF could not be parsed.'] : [],
		warnings: [],
		preparation_fingerprint: status === 'processing' ? null : `fingerprint-${documentId}`,
		input_fingerprint: `input-${documentId}`,
		started_at: '2026-08-27T00:00:01Z',
		finished_at: status === 'failed' ? '2026-08-27T00:01:00Z' : null
	};
}

function discoveryScope(status = 'active') {
	return {
		work_item_id: 'work_discovery',
		workspace_id: workspaceId,
		status,
		title: 'Discover research objectives',
		kind: 'workspace_analysis',
		current_stage: status === 'completed' ? 'objectives_created' : 'discovering_objectives',
		document_ids: readyDocumentIds,
		revision: 1
	};
}

async function mockCurrentDocumentApis(page: Page) {
	const documents = [
		document(readyDocumentIds[0], 'ready', 'grain-structure.pdf'),
		document(readyDocumentIds[1], 'ready', 'tensile-strength.pdf'),
		document('doc_processing', 'processing', 'elongation.pdf'),
		document('doc_failed', 'failed', 'damaged-scan.pdf')
	];
	let objectives: Record<string, unknown>[] = [];
	const preparationRequests: string[] = [];
	const discoveryBodies: unknown[] = [];

	await page.route('**/*', async (route) => {
		const url = new URL(route.request().url());
		const path = url.pathname;
		const method = route.request().method();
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
		if (path === '/api/v1/workspaces') {
			return route.fulfill(json({ items: [] }));
		}
		if (path === `/api/v1/workspaces/${workspaceId}`) {
			return route.fulfill(
				json({
					workspace_id: workspaceId,
					id: workspaceId,
					name: 'Independent paper preparation',
					description: 'Current document workflow fixture',
					status: 'processing',
					paper_count: documents.length,
					documents
				})
			);
		}
		if (path === `/api/v1/workspaces/${workspaceId}/documents` && method === 'GET') {
			return route.fulfill(json({ count: documents.length, items: documents }));
		}
		if (path === `/api/v1/workspaces/${workspaceId}/documents/profiles` && method === 'GET') {
			const items = documents
				.filter((item) => item.status === 'ready')
				.map((item) => ({
					document_id: item.document_id,
					doc_type: 'experimental',
					description: 'Characterization of prepared metal samples',
					source_fingerprint: item.source_fingerprint,
					profile_fingerprint: item.profile_fingerprint,
					profile_version: item.document_analysis_version,
					generated_at: item.updated_at
				}));
			return route.fulfill(
				json({ workspace_id: workspaceId, count: items.length, total: items.length, items })
			);
		}
		if (path.endsWith('/preparation') && method === 'GET') {
			const documentId = path.split('/').at(-2)!;
			const status =
				documentId === 'doc_failed'
					? 'failed'
					: readyDocumentIds.includes(documentId)
						? 'ready'
						: 'processing';
			return route.fulfill(
				json(
					status === 'ready'
						? {
								...preparationState(documentId, 'processing'),
								status: 'ready',
								progress_percent: 100
							}
						: preparationState(documentId, status)
				)
			);
		}
		if (
			path === `/api/v1/workspaces/${workspaceId}/documents/doc_failed/preparation` &&
			method === 'POST'
		) {
			preparationRequests.push(path);
			return route.fulfill(json(preparationState('doc_failed', 'processing'), 202));
		}
		if (path === '/api/v1/research-work-items/work_discovery' && method === 'GET') {
			return route.fulfill(json(discoveryScope('completed')));
		}
		if (path === `/api/v1/workspaces/${workspaceId}/objectives` && method === 'GET') {
			return route.fulfill(json({ workspace_id: workspaceId, objectives }));
		}
		if (path === `/api/v1/workspaces/${workspaceId}/objective-discovery` && method === 'POST') {
			discoveryBodies.push(route.request().postDataJSON());
			objectives = [
				{
					workspace_id: workspaceId,
					objective_id: 'obj_energy_grain',
					question: 'How does laser energy input affect grain morphology?',
					material_scope: ['Ti-6Al-4V'],
					variables: ['laser energy input'],
					outcomes: ['grain morphology'],
					seed_document_ids: readyDocumentIds,
					confirmation_status: 'candidate'
				}
			];
			return route.fulfill(json(discoveryScope()));
		}

		return route.fulfill(json({ detail: `unhandled test route: ${method} ${path}` }, 404));
	});

	return { discoveryBodies, preparationRequests };
}

async function expectNoHorizontalOverflow(page: Page) {
	const hasOverflow = await page.evaluate(
		() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) > innerWidth + 1
	);
	expect(hasOverflow).toBe(false);
}

test('ready papers remain usable while other papers process or fail', async ({ page }) => {
	await page.emulateMedia({ reducedMotion: 'reduce' });
	const requests = await mockCurrentDocumentApis(page);
	await page.setViewportSize({ width: 1440, height: 900 });

	await page.goto(`/workspaces/${workspaceId}`);

	await expect(page.getByRole('heading', { name: 'Research overview' })).toBeVisible();
	const uploadButton = page.getByRole('button', { name: 'Upload documents' }).last();
	await expect(uploadButton).toBeEnabled();
	await expect(page.getByText('Parsing this paper.')).toBeVisible();
	await page.getByText('1 paper(s) need attention', { exact: true }).click();
	await expect(
		page.getByText('Paper preparation failed. Retry this paper when ready.')
	).toBeVisible();
	await expect(page.getByText('The PDF could not be parsed.')).toHaveCount(0);
	await page.getByRole('button', { name: 'Retry' }).click();
	await expect(page.getByText('1 paper preparation run(s) queued.')).toBeVisible();
	expect(requests.preparationRequests).toEqual([
		`/api/v1/workspaces/${workspaceId}/documents/doc_failed/preparation`
	]);

	const discoveryButton = page.getByRole('button', { name: 'Form research questions from 2' });
	await expect(discoveryButton).toBeEnabled();
	await discoveryButton.click();

	expect(requests.discoveryBodies).toEqual([{ document_ids: readyDocumentIds }]);
	await expect(
		page.getByText('Research question formation completed with 1 candidate(s).')
	).toBeVisible();
	await expect(page.getByRole('link', { name: 'Enter research objectives' })).toBeVisible();
	await expect(uploadButton).toBeEnabled();
	await expectNoHorizontalOverflow(page);

	await page.setViewportSize({ width: 390, height: 844 });
	await expect(uploadButton).toBeVisible();
	await expectNoHorizontalOverflow(page);
});
