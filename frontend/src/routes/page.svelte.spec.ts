import { page } from 'vitest/browser';
import { tick } from 'svelte';
import { get } from 'svelte/store';
import { describe, expect, it, vi } from 'vitest';
import { cleanup, render } from 'vitest-browser-svelte';
import { workspaces } from '$lib/workspace/workspaces';
import { authState } from './_shared/authState';
import Page from './+page.svelte';

describe('/+page.svelte', () => {
	it('should render h1', async () => {
		render(Page);

		const heading = page.getByRole('heading', { level: 1 });
		await expect.element(heading).toBeInTheDocument();
	});

	it('polls a workspace needing attention until its other paper finishes', async () => {
		function response(status: string) {
			const workspace = {
				workspace_id: 'lab',
				name: 'Lab',
				status: 'uploaded',
				paper_count: 2,
				documents: [
					{ document_id: 'a', status: 'partial_success' },
					{ document_id: 'b', status }
				]
			};
			return Response.json({ code: 200, message: 'OK', data: { items: [workspace] }, meta: null });
		}
		const fetchList = vi
			.fn()
			.mockResolvedValueOnce(response('processing'))
			.mockResolvedValueOnce(response('ready'));
		vi.stubGlobal('fetch', fetchList);
		vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
		try {
			authState.set({
				status: 'authenticated',
				user: { user_id: 'reader', email: 'r@example.test' }
			});
			render(Page);
			await vi.waitFor(() =>
				expect(document.querySelector('.status-badge.attention')).not.toBeNull()
			);
			expect(fetchList).toHaveBeenCalledTimes(1);
			expect(get(workspaces)[0].documents[1].status).toBe('processing');
			document.querySelector<HTMLButtonElement>('.row-menu > button')!.click();
			await tick();
			const retry = document.querySelector<HTMLButtonElement>('.row-menu__panel button')!;
			expect(retry.disabled).toBe(true);
			await vi.advanceTimersByTimeAsync(2500);
			expect(fetchList).toHaveBeenCalledTimes(2);
			await vi.waitFor(() => expect(get(workspaces)[0].documents[1].status).toBe('ready'));
			expect(document.querySelector('.status-badge.attention')).not.toBeNull();
			expect(retry.disabled).toBe(false);
			await vi.advanceTimersByTimeAsync(5000);
			expect(fetchList).toHaveBeenCalledTimes(2);
		} finally {
			cleanup();
			authState.set({ status: 'loading', user: null });
			workspaces.set([]);
			vi.useRealTimers();
			vi.unstubAllGlobals();
		}
	});
});
