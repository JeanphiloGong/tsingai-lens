import { expect, test } from '@playwright/test';

test('previews filters before freezing an export and downloads only when ready', async ({
	page
}) => {
	const origin = process.env.DATASET_TEST_ORIGIN ?? 'http://localhost:4173';
	const postedFilters: unknown[] = [];
	const previewScopes: URLSearchParams[] = [];
	let statusReads = 0;
	let downloads = 0;
	let exportFails = false;
	const candidates = ['candidate-a', 'candidate-b'].map((candidate_id) => ({
		candidate_id,
		task_id: 'task-a',
		output_id: 'output-a',
		task_family: 'evidence_qa',
		completed_at: '2026-12-06T00:00:00Z',
		feedback: [],
		annotation: { satisfaction: 'positive' },
		decision: { status: 'eligible' },
		split: 'train'
	}));
	const run = {
		export_id: 'sft_export_fixture',
		mode: 'stream',
		row_count: 0,
		digest: null,
		download_expires_at: null,
		error: null,
		dataset_contract: 'sft-v1'
	};
	const respond = (data: unknown) => ({
		json: { code: 200, message: 'success', data, meta: null }
	});

	await page.route('**/user-api/v1/me', (route) =>
		route.fulfill({ json: { user_id: 'operator', email: 'operator@example.test' } })
	);
	await page.route('**/user-api/v1/me/permissions', (route) =>
		route.fulfill({ json: { permission_codes: ['training_data.read', 'training_data.export'] } })
	);
	await page.route('**/api/v1/sft/candidates?*', (route) =>
		route.fulfill(
			respond({
				summary: { waiting_count: 1, processed_count: 3, failed_count: 0, exportable_count: 3 },
				items: candidates,
				total_count: candidates.length,
				offset: 0,
				limit: 25
			})
		)
	);
	await page.route('**/api/v1/sft/candidates/candidate-*', (route) => {
		const id = new URL(route.request().url()).pathname.split('/').at(-1);
		return route.fulfill(
			respond({
				...candidates.find((candidate) => candidate.candidate_id === id),
				processing_state: 'processed',
				operations: [],
				messages: [],
				citations: []
			})
		);
	});
	await page.route('**/api/v1/sft/exports**', (route) => {
		const url = new URL(route.request().url());
		if (url.pathname.endsWith('/preview')) {
			const families = url.searchParams.getAll('task_families');
			previewScopes.push(url.searchParams);
			return route.fulfill(
				respond({
					exportable_count: families.length ? 2 : 3,
					split_counts: { train: 1, validation: 1, test: families.length ? 0 : 1 },
					estimated_bytes: 2048,
					dataset_contract: 'sft-v1'
				})
			);
		}
		if (route.request().method() === 'POST') {
			postedFilters.push(route.request().postDataJSON());
			return route.fulfill(
				respond(
					exportFails
						? { ...run, status: 'failed', error: 'export_failed' }
						: { ...run, status: 'queued' }
				)
			);
		}
		if (url.pathname.endsWith('/download')) {
			downloads += 1;
			return route.fulfill({ contentType: 'application/zip', body: 'fixture download' });
		}
		statusReads += 1;
		return route.fulfill(
			respond({ ...run, status: 'completed', row_count: 2, digest: 'a'.repeat(64) })
		);
	});

	await page.setViewportSize({ width: 390, height: 780 });
	await page.goto(`${origin}/dataset`);
	const trigger = page.getByRole('button', { name: 'Export matching data' });
	const dialog = page.getByRole('dialog', { name: 'Export dataset' });
	const confirm = dialog.getByRole('button', { name: 'Confirm export' });

	await trigger.click();
	await expect(dialog.getByText('2 KiB')).toBeVisible();
	await expect(confirm).toBeEnabled();
	await page.keyboard.press('Escape');
	await expect(dialog).toBeHidden();
	await expect(trigger).toBeFocused();
	expect(postedFilters).toEqual([]);

	const list = page.getByRole('region', { name: 'Candidate records' });
	const first = list.getByRole('button', { name: /candidate-a/ });
	await first.focus();
	await expect(first).toBeFocused();
	await first.press('Enter');
	const drawer = page.getByRole('dialog', { name: 'evidence_qa' });
	await expect(drawer.getByRole('button', { name: 'Close details' })).toBeFocused();
	await page.keyboard.press('Shift+Tab');
	expect(
		await page.evaluate(
			() =>
				!document.activeElement ||
				document.activeElement === document.body ||
				!!document.activeElement.closest('#candidate-drawer')
		)
	).toBe(true);
	await drawer.getByRole('button', { name: 'Next' }).click();
	await expect(drawer.getByText('candidate-b')).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(drawer).toBeHidden();
	await expect(first).toBeFocused();

	const from = page.locator('.filters input[type="datetime-local"]').first();
	const to = page.locator('.filters input[type="datetime-local"]').last();
	await from.fill('2026-12-07T00:00');
	await to.fill('2026-12-06T00:00');
	await page.getByRole('button', { name: 'Apply filters' }).click();
	await expect(page.getByRole('alert')).toContainText('The end time must be later');
	await expect(page).not.toHaveURL(/completed_from/);
	await from.fill('');
	await to.fill('');
	await page.getByRole('combobox', { name: 'Status', exact: true }).selectOption('ready');
	await page.getByRole('button', { name: 'Apply filters' }).click();
	await expect(page).toHaveURL(/status=ready/);
	await page.getByRole('button', { name: 'Completed', exact: true }).click();
	await expect(page).toHaveURL(/sort=newest/);
	await page.reload();
	await expect(page.getByRole('combobox', { name: 'Status', exact: true })).toHaveValue('ready');
	await expect(page.getByRole('columnheader', { name: 'Completed', exact: true })).toHaveAttribute(
		'aria-sort',
		'descending'
	);

	await list.getByRole('checkbox', { name: 'Select all candidates on this page' }).check();
	await page.getByRole('button', { name: 'Export selected (2)' }).click();
	await expect(confirm).toBeEnabled();
	await dialog.getByRole('textbox', { name: 'Task family' }).fill('evidence_qa');
	await expect(confirm).toBeDisabled();
	await dialog.getByRole('button', { name: 'Update preview' }).click();
	await expect(confirm).toBeEnabled();
	expect(previewScopes.at(-1)?.getAll('task_families')).toEqual(['evidence_qa']);
	expect(previewScopes.at(-1)?.getAll('candidate_ids')).toEqual(['candidate-a', 'candidate-b']);
	expect(previewScopes.at(-1)?.get('status')).toBe('ready');

	await confirm.click();
	await expect(dialog.getByText('Export ready')).toBeVisible();
	expect(postedFilters).toEqual([
		{
			task_families: ['evidence_qa'],
			status: 'ready',
			candidate_ids: ['candidate-a', 'candidate-b']
		}
	]);
	expect(statusReads).toBe(1);
	expect(downloads).toBe(0);
	await dialog.getByRole('button', { name: 'Close', exact: true }).click();
	await page.getByRole('button', { name: 'Export selected (2)' }).click();
	await expect(dialog.getByText('Export ready')).toBeVisible();
	const download = page.waitForEvent('download');
	await dialog.getByRole('button', { name: 'Download ZIP' }).click();
	expect((await download).suggestedFilename()).toBe('sft-sft_export_fixture.zip');

	exportFails = true;
	await dialog.getByRole('button', { name: 'Start new export' }).click();
	await expect(confirm).toBeEnabled();
	await confirm.click();
	await expect(dialog.getByRole('alert')).toContainText('The ZIP could not be prepared.');
	expect(downloads).toBe(1);
	exportFails = false;
	await dialog.getByRole('button', { name: 'Start new export' }).click();
	await expect(confirm).toBeEnabled();
});
