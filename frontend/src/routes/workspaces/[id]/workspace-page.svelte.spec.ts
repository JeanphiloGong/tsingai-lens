import { page as browserPage } from 'vitest/browser';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render } from 'vitest-browser-svelte';

const { pageStore, fetchMock } = vi.hoisted(() => ({
	pageStore: {
		subscribe(run: (value: { params: { id: string }; url: URL }) => void) {
			run({ params: { id: 'col_123' }, url: new URL('http://localhost/workspaces/col_123') });
			return () => undefined;
		}
	},
	fetchMock: vi.fn()
}));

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
	document_analysis_version: 'paper-map.v1',
	source_fingerprint: 'source-fingerprint-ready',
	profile_fingerprint: 'profile-fingerprint-ready',
	preparation_fingerprint: 'fingerprint-ready'
};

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
				return jsonResponse({ items: [readyDocument, storedDocument] });
			}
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

	it('keeps upload available while another document is preparing', async () => {
		render(Page);
		await expect.element(browserPage.getByText('Parsing paper.')).toBeInTheDocument();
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
