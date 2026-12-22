import { page as browserPage } from 'vitest/browser';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render } from 'vitest-browser-svelte';

const { pageStore, fetchMock, navigate } = vi.hoisted(() => {
	const subscribers = new Set<(value: { params: { id: string } }) => void>();
	return {
		pageStore: {
			subscribe(run: (value: { params: { id: string } }) => void) {
				run({ params: { id: 'col_123' } });
				subscribers.add(run);
				return () => subscribers.delete(run);
			}
		},
		navigate(id: string) {
			for (const run of subscribers) run({ params: { id } });
		},
		fetchMock: vi.fn()
	};
});

vi.mock('$app/stores', () => ({ page: pageStore }));
vi.stubGlobal('fetch', fetchMock);

const Page = (await import('./+page.svelte')).default;

afterEach(cleanup);

function jsonResponse(data: unknown, code = 200, message = 'success') {
	return new Response(JSON.stringify({ code, message, data, meta: null }), {
		status: 200,
		headers: { 'Content-Type': 'application/json' }
	});
}

const readyDocument = {
	document_id: 'doc_ready',
	filename: 'ready-paper.pdf',
	storage_key: 'col_123/ready.pdf',
	sha256: 'a'.repeat(64),
	media_type: 'application/pdf',
	status: 'ready',
	size_bytes: 1024,
	created_at: '2026-08-27T00:00:00Z',
	updated_at: '2026-08-27T00:01:00Z',
	parser_version: 'source-runtime.v1',
	document_analysis_version: 'document_profile.v2',
	source_fingerprint: 'source-fingerprint-ready',
	profile_fingerprint: 'profile-fingerprint-ready',
	preparation_fingerprint: 'fingerprint-ready'
};

const olderPaper = {
	...readyDocument,
	document_id: 'doc_older',
	filename: 'older.pdf',
	document_analysis_version: 'document_profile.v1'
};

function profiles(ids: string[], total = ids.length, workspace_id = 'col_123') {
	return jsonResponse({
		workspace_id,
		total,
		count: ids.length,
		items: ids.map((document_id) => ({
			document_id,
			description: 'Steel samples',
			doc_type: 'experimental'
		}))
	});
}

const storedDocument = {
	...readyDocument,
	document_id: 'doc_stored',
	filename: 'stored-paper.pdf',
	status: 'stored',
	source_fingerprint: null,
	profile_fingerprint: null,
	preparation_fingerprint: null
};

function preparationState(
	documentId: string,
	status: string,
	overrides: Record<string, unknown> = {}
) {
	return {
		workspace_id: 'col_123',
		document_id: documentId,
		status,
		current_stage: status === 'processing' || status === 'failed' ? 'source_parsing' : 'ready',
		progress_percent: status === 'processing' ? 55 : 100,
		progress_detail: status === 'processing' ? { message: 'Parsing paper.' } : {},
		errors: status === 'failed' ? ['The PDF could not be parsed.'] : [],
		warnings: [],
		preparation_fingerprint: status === 'ready' ? 'fingerprint-' + documentId : null,
		input_fingerprint: 'input-' + documentId,
		started_at: '2026-08-27T00:00:01Z',
		finished_at: status === 'processing' ? null : '2026-08-27T00:01:00Z',
		...overrides
	};
}

function discoveryScope(overrides: Record<string, unknown> = {}) {
	return {
		work_item_id: 'work_discovery',
		workspace_id: 'col_123',
		title: 'Discover research objectives',
		kind: 'workspace_analysis',
		status: 'active',
		current_stage: 'discovering_objectives',
		document_ids: ['doc_ready'],
		revision: 1,
		...overrides
	};
}

describe('current workspace document workflow', () => {
	beforeEach(() => {
		fetchMock.mockReset();
		fetchMock.mockImplementation(async (input: string | URL | Request, init?: RequestInit) => {
			const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
			const url = new URL(raw, 'http://localhost');
			const method = input instanceof Request ? input.method : (init?.method ?? 'GET');
			if (url.pathname.endsWith('/documents') && method === 'GET') {
				return jsonResponse({
					items: [readyDocument, { ...storedDocument, status: 'processing' }]
				});
			}
			if (url.pathname.endsWith('/documents/profiles')) return profiles(['doc_ready']);
			if (url.pathname.endsWith('/preparation') && method === 'GET') {
				const documentId = url.pathname.split('/').at(-2)!;
				return jsonResponse(
					preparationState(documentId, documentId === 'doc_ready' ? 'ready' : 'processing')
				);
			}
			if (url.pathname.endsWith('/objectives') && method === 'GET') {
				return jsonResponse({ workspace_id: 'col_123', objectives: [] });
			}
			if (url.pathname.endsWith('/preparation') && method === 'POST') {
				const documentId = url.pathname.split('/').at(-2)!;
				return jsonResponse(preparationState(documentId, 'processing'));
			}
			if (url.pathname.endsWith('/objective-discovery') && method === 'POST') {
				return jsonResponse(discoveryScope());
			}
			throw new Error('unexpected request: ' + method + ' ' + url.pathname);
		});
	});

	it('shows an Objective load failure without claiming the workspace has no objectives', async () => {
		const normal = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation(async (...args) => {
			if (String(args[0]).endsWith('/objectives')) {
				return jsonResponse({}, 200205, 'Objectives are unavailable.');
			}
			return normal(...args);
		});
		render(Page);
		await expect.element(browserPage.getByRole('alert')).toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('button', { name: 'Form research questions from 1' }))
			.not.toBeInTheDocument();
	});

	it('does not request per-paper progress or show a progress bar for 100 ready papers', async () => {
		const normal = fetchMock.getMockImplementation()!;
		const identifiers = Array.from({ length: 100 }, (_, i) => `ready-${i}`);
		fetchMock.mockImplementation(async (...args) => {
			if (String(args[0]).includes('/documents/profiles')) return profiles(identifiers);
			if (String(args[0]).endsWith('/documents')) {
				return jsonResponse({
					items: identifiers.map((document_id) => ({ ...readyDocument, document_id }))
				});
			}
			return normal(...args);
		});
		render(Page);
		await expect
			.element(browserPage.getByRole('button', { name: 'Form research questions from 100' }))
			.toBeEnabled();
		expect(
			fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/preparation'))
		).toHaveLength(0);
		expect(
			fetchMock.mock.calls.filter(([url]) => String(url).includes('/documents/profiles'))
		).toHaveLength(1);
		await expect.element(browserPage.getByRole('progressbar')).not.toBeInTheDocument();
	});

	it('keeps older Sources readable and prepares only the explicitly chosen paper', async () => {
		const normal = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation(async (...args) => {
			const url = String(args[0]);
			if (url.endsWith('/documents'))
				return jsonResponse({
					items: [
						olderPaper,
						{
							...olderPaper,
							document_id: 'second',
							filename: 'second.pdf',
							profile_fingerprint: null
						}
					]
				});
			if (url.includes('/documents/profiles'))
				return jsonResponse({ code: 'document_profiles_not_ready' }, 200204);
			return normal(...args);
		});
		render(Page);
		await expect
			.element(browserPage.getByRole('heading', { name: 'Papers are available to read' }))
			.toBeVisible();
		await expect
			.element(browserPage.getByRole('button', { name: /Form research questions/ }))
			.not.toBeInTheDocument();
		await browserPage.getByText('2 paper(s) need a profile for new research questions').click();
		await expect
			.element(browserPage.getByRole('link', { name: 'older.pdf' }))
			.toHaveAttribute('href', '/workspaces/col_123/documents/doc_older');
		const posts = () =>
			fetchMock.mock.calls
				.filter(([, init]) => init?.method === 'POST')
				.map(([url]) => String(url));
		expect(posts()).toEqual([]);
		await browserPage.getByRole('button', { name: 'Update profile older.pdf' }).click();
		await expect.element(browserPage.getByText('1 processing')).toBeVisible();
		expect(posts()).toEqual(['/api/v1/workspaces/col_123/documents/doc_older/preparation']);
	});

	it('uses all profile pages and only includes prepared, profiled papers in discovery', async () => {
		const normal = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation(async (...args) => {
			const url = new URL(String(args[0]), 'http://localhost');
			if (url.pathname.endsWith('/documents'))
				return jsonResponse({
					items: [olderPaper, readyDocument, { ...storedDocument, status: 'partial_success' }]
				});
			if (url.pathname.endsWith('/profiles'))
				return url.searchParams.get('offset') === '0'
					? profiles(['doc_stored'], 2)
					: profiles(['doc_ready'], 2);
			if (url.pathname.endsWith('/preparation'))
				return jsonResponse(preparationState('doc_stored', 'partial_success'));
			return normal(...args);
		});
		render(Page);
		await expect
			.element(browserPage.getByText('1 paper(s) need a profile for new research questions'))
			.toBeInTheDocument();
		await browserPage.getByRole('button', { name: 'Form research questions from 1' }).click();
		const post = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/objective-discovery'));
		expect(JSON.parse(String(post?.[1].body))).toEqual({ document_ids: ['doc_ready'] });
	});

	it('keeps existing results and does not suggest reprocessing on a failed profile check', async () => {
		const normal = fetchMock.getMockImplementation()!;
		fetchMock.mockImplementation(async (...args) => {
			const url = String(args[0]);
			if (url.endsWith('/objectives'))
				return jsonResponse({
					workspace_id: 'col_123',
					objectives: [{ objective_id: 'obj', published_analysis_version: 1 }]
				});
			if (url.includes('/documents/profiles'))
				return jsonResponse({ code: 'identity_unavailable' }, 200205);
			return normal(...args);
		});
		render(Page);
		await expect
			.element(browserPage.getByRole('alert'))
			.toHaveTextContent('could not check paper profiles');
		await expect
			.element(browserPage.getByRole('link', { name: 'Enter research objectives' }))
			.toBeVisible();
		await expect.element(browserPage.getByText(/need a profile/)).not.toBeInTheDocument();
	});

	it('ignores a late profile check after navigating to a different workspace', async () => {
		let complete!: (r: Response) => void;
		const slow = new Promise<Response>((resolve) => {
			complete = resolve;
		});
		fetchMock.mockImplementation(async (input) => {
			const path = String(input);
			const workspace = path.includes('col_next') ? 'col_next' : 'col_123';
			if (path.endsWith('/documents')) return jsonResponse({ items: [readyDocument] });
			if (path.endsWith('/objectives'))
				return jsonResponse({ workspace_id: workspace, objectives: [] });
			if (path.includes('/profiles'))
				return workspace === 'col_next' ? profiles(['doc_ready'], 1, workspace) : slow;
			throw new Error('unexpected request');
		});
		render(Page);
		await vi.waitFor(() =>
			expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/profiles'))).toBe(true)
		);
		navigate('col_next');
		const action = browserPage.getByRole('button', { name: 'Form research questions from 1' });
		await expect.element(action).toBeEnabled();
		complete(jsonResponse({ code: 'document_profiles_not_ready' }, 200204));
		await new Promise((resolve) => setTimeout(resolve, 0));
		await expect.element(action).toBeEnabled();
		await expect.element(browserPage.getByText(/need a profile/)).not.toBeInTheDocument();
	});

	it('keeps upload available while another document is preparing', async () => {
		render(Page);
		await expect.element(browserPage.getByText('Parsing paper.')).toBeInTheDocument();
		expect(
			fetchMock.mock.calls
				.filter(([url]) => String(url).endsWith('/preparation'))
				.map(([url]) => String(url))
		).toEqual(['/api/v1/workspaces/col_123/documents/doc_stored/preparation']);
		await expect.element(browserPage.getByText('1 / 2 papers ready')).toBeInTheDocument();
		await expect
			.element(browserPage.getByRole('progressbar'))
			.toHaveAttribute('aria-valuenow', '78');
		await expect
			.element(browserPage.getByRole('button', { name: 'Upload documents' }))
			.not.toBeDisabled();
	});

	it('forms research questions through a workspace analysis Work Item', async () => {
		render(Page);
		await browserPage.getByRole('button', { name: 'Form research questions from 1' }).click();
		const discoveryCall = fetchMock.mock.calls.find(([input]) =>
			String(input).includes('/objective-discovery')
		);
		expect(discoveryCall).toBeDefined();
		expect(JSON.parse(String(discoveryCall?.[1]?.body))).toEqual({ document_ids: ['doc_ready'] });
	});

	it('polls the Work Item and refreshes objectives after discovery completes', async () => {
		let reads = 0;
		fetchMock.mockImplementation(async (input: string | URL | Request, init?: RequestInit) => {
			const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
			const url = new URL(raw, 'http://localhost');
			const method = input instanceof Request ? input.method : (init?.method ?? 'GET');
			if (url.pathname.endsWith('/documents')) return jsonResponse({ items: [readyDocument] });
			if (url.pathname.endsWith('/profiles')) return profiles(['doc_ready']);
			if (url.pathname.endsWith('/preparation'))
				return jsonResponse(preparationState('doc_ready', 'ready'));
			if (url.pathname.endsWith('/objectives')) {
				return jsonResponse({
					workspace_id: 'col_123',
					objectives: reads
						? [
								{
									objective_id: 'obj-1',
									question: 'How does heat affect strength?',
									confirmation_status: 'candidate'
								}
							]
						: []
				});
			}
			if (url.pathname.endsWith('/objective-discovery') && method === 'POST')
				return jsonResponse(discoveryScope());
			if (url.pathname.endsWith('/research-work-items/work_discovery')) {
				reads += 1;
				return jsonResponse(discoveryScope({ current_stage: 'objectives_created' }));
			}
			throw new Error('unexpected request: ' + method + ' ' + url.pathname);
		});
		render(Page);
		await expect
			.element(browserPage.getByRole('button', { name: 'Form research questions from 1' }))
			.toBeInTheDocument();
		await browserPage.getByRole('button', { name: 'Form research questions from 1' }).click();
		await new Promise((resolve) => setTimeout(resolve, 2700));
		await expect
			.element(browserPage.getByRole('link', { name: 'Enter research objectives' }))
			.toHaveAttribute('href', '/workspaces/col_123/objectives');
		expect(reads).toBeGreaterThan(0);
	});
});
