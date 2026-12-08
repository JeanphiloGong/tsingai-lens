import { expect, test } from '@playwright/test';

test('previews filters before freezing an export and downloads only when ready', async ({
	page
}) => {
	const origin = process.env.DATASET_TEST_ORIGIN ?? 'http://localhost:4173';
	const postedFilters: unknown[] = [];
	const previewFamilies: string[][] = [];
	let statusReads = 0;
	let downloads = 0;
	let exportFails = false;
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
				items: [],
				total_count: 0,
				offset: 0,
				limit: 25
			})
		)
	);
	await page.route('**/api/v1/sft/exports**', (route) => {
		const url = new URL(route.request().url());
		if (url.pathname.endsWith('/preview')) {
			const families = url.searchParams.getAll('task_families');
			previewFamilies.push(families);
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
	const dialog = page.getByRole('dialog', { name: 'Export matching data' });
	const confirm = dialog.getByRole('button', { name: 'Confirm export' });

	await trigger.click();
	await expect(dialog.getByText('2 KiB')).toBeVisible();
	await expect(confirm).toBeEnabled();
	await page.keyboard.press('Escape');
	await expect(dialog).toBeHidden();
	await expect(trigger).toBeFocused();
	expect(postedFilters).toEqual([]);

	await trigger.click();
	await expect(confirm).toBeEnabled();
	await dialog.getByRole('textbox', { name: 'Task family' }).fill('evidence_qa');
	await expect(confirm).toBeDisabled();
	await dialog.getByRole('button', { name: 'Update preview' }).click();
	await expect(confirm).toBeEnabled();
	expect(previewFamilies.at(-1)).toEqual(['evidence_qa']);

	const download = page.waitForEvent('download');
	await confirm.click();
	expect((await download).suggestedFilename()).toBe('sft-sft_export_fixture.zip');
	await expect(dialog.getByText('Export ready')).toBeVisible();
	expect(postedFilters).toEqual([{ task_families: ['evidence_qa'] }]);
	expect(statusReads).toBe(1);
	expect(downloads).toBe(1);
	await expect(dialog.getByRole('button', { name: 'Download ZIP' })).toBeVisible();

	await dialog.getByRole('button', { name: 'Close', exact: true }).click();
	exportFails = true;
	await trigger.click();
	await expect(confirm).toBeEnabled();
	await confirm.click();
	await expect(dialog.getByRole('alert')).toContainText('The ZIP could not be prepared.');
	expect(downloads).toBe(1);
});
