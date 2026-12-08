<script lang="ts">
	import { onMount } from 'svelte';
	import { errorMessage } from '../_shared/api';
	import { t } from '../_shared/i18n';
	import {
		createAndWaitForSftExport,
		downloadSftExport,
		readSftExport,
		readSftExportPreview,
		type SftExport,
		type SftExportFilters,
		type SftExportPreview
	} from '../_shared/trainingData';

	export let initialFrom: string;
	export let initialTo: string;
	export let initialFamily: string;
	export let onClose: () => void;

	const splits = ['train', 'validation', 'test'] as const;
	let dialog: HTMLDialogElement;
	let completedFrom = initialFrom;
	let completedTo = initialTo;
	let taskFamily = initialFamily;
	let filters: SftExportFilters;
	let preview: SftExportPreview | null = null;
	let previewedFilters: SftExportFilters | null = null;
	let previewLoading = false;
	let working = false;
	let error = '';
	let run: SftExport | null = null;

	$: filters = {
		completed_from: completedFrom ? new Date(completedFrom).toISOString() : undefined,
		completed_to: completedTo ? new Date(completedTo).toISOString() : undefined,
		task_families: taskFamily
			.split(',')
			.map((family) => family.trim())
			.filter(Boolean)
	};
	$: currentPreview = JSON.stringify(filters) === JSON.stringify(previewedFilters) ? preview : null;

	onMount(() => {
		dialog.showModal();
		void loadPreview();
		return () => {
			dialog?.close();
		};
	});

	async function loadPreview() {
		const selection = filters;
		previewLoading = true;
		preview = null;
		error = '';
		try {
			preview = await readSftExportPreview(selection);
			previewedFilters = selection;
		} catch (err) {
			error = errorMessage(err);
		} finally {
			previewLoading = false;
		}
	}

	async function confirmExport() {
		if (!currentPreview?.exportable_count || !previewedFilters || working) return;
		working = true;
		error = '';
		try {
			run = await createAndWaitForSftExport(previewedFilters, (value) => (run = value));
			if (run.status === 'completed') await downloadSftExport(run.export_id);
		} catch (err) {
			error = errorMessage(err);
		} finally {
			working = false;
		}
	}

	async function continueExport() {
		working = true;
		error = '';
		try {
			if (run?.status === 'completed') {
				await downloadSftExport(run.export_id);
			} else if (run) {
				run = await readSftExport(run.export_id);
			}
		} catch (err) {
			error = errorMessage(err);
		} finally {
			working = false;
		}
	}
</script>

<dialog bind:this={dialog} aria-labelledby="dataset-export-title" on:close={onClose}>
	<header>
		<h2 id="dataset-export-title">{$t('workspace.dataset.export')}</h2>
		<button class="btn btn--ghost btn--small" type="button" on:click={() => dialog.close()}>
			{$t('workspace.dataset.exportClose')}
		</button>
	</header>

	{#if !run}
		<form on:submit|preventDefault={loadPreview}>
			<label>
				{$t('workspace.dataset.completedFrom')}
				<input type="datetime-local" bind:value={completedFrom} disabled={working} />
			</label>
			<label>
				{$t('workspace.dataset.completedTo')}
				<input type="datetime-local" bind:value={completedTo} disabled={working} />
			</label>
			<label class="family">
				{$t('workspace.dataset.taskFamily')}
				<input
					bind:value={taskFamily}
					placeholder={$t('workspace.dataset.taskFamilyHint')}
					disabled={working}
				/>
			</label>
			<button class="btn btn--ghost btn--small" type="submit" disabled={previewLoading || working}>
				{$t('workspace.dataset.exportPreview')}
			</button>
		</form>

		{#if previewLoading}
			<p role="status">{$t('workspace.dataset.exportPreviewLoading')}</p>
		{:else if currentPreview}
			<div aria-live="polite" class="export-preview">
				<dl>
					<div>
						<dt>{$t('workspace.dataset.exportable')}</dt>
						<dd>{currentPreview.exportable_count}</dd>
					</div>
					{#each splits as split (split)}
						<div>
							<dt>{$t(`workspace.dataset.exportSplits.${split}`)}</dt>
							<dd>{currentPreview.split_counts[split]}</dd>
						</div>
					{/each}
					<div>
						<dt>{$t('workspace.dataset.exportSize')}</dt>
						<dd>{Math.ceil(currentPreview.estimated_bytes / 1024).toLocaleString()} KiB</dd>
					</div>
					<div>
						<dt>{$t('workspace.dataset.version')}</dt>
						<dd>{currentPreview.dataset_contract}</dd>
					</div>
				</dl>
				<p>
					{$t(
						currentPreview.exportable_count
							? 'workspace.dataset.exportConfirmHint'
							: 'workspace.dataset.exportEmpty'
					)}
				</p>
			</div>
		{/if}

		{#if working}
			<p role="status">{$t('workspace.dataset.exporting')}</p>
		{/if}
		<footer>
			<button
				class="btn btn--primary"
				type="button"
				on:click={confirmExport}
				disabled={working || previewLoading || !currentPreview?.exportable_count}
			>
				{$t('workspace.dataset.exportConfirm')}
			</button>
		</footer>
	{:else}
		<p role="status">{$t(`workspace.dataset.exportStatuses.${run.status}`)}</p>
		{#if run.status === 'completed'}
			<dl>
				<div>
					<dt>{$t('workspace.dataset.exportRows')}</dt>
					<dd>{run.row_count}</dd>
				</div>
				{#if run.digest}
					<div class="digest">
						<dt>SHA-256</dt>
						<dd>{run.digest}</dd>
					</div>
				{/if}
			</dl>
		{:else if run.status === 'failed'}
			<p role="alert">{$t('workspace.dataset.exportFailed')}</p>
		{/if}
		{#if run.status !== 'failed'}
			<footer>
				<button class="btn btn--primary" type="button" on:click={continueExport} disabled={working}>
					{$t(
						run.status === 'completed'
							? 'workspace.dataset.exportDownload'
							: 'workspace.dataset.exportCheckStatus'
					)}
				</button>
			</footer>
		{/if}
	{/if}

	{#if error}<p class="export-error" role="alert">{error}</p>{/if}
</dialog>

<style>
	dialog {
		box-sizing: border-box;
		width: min(34rem, calc(100% - 2rem));
		max-height: calc(100dvh - 2rem);
		overflow-y: auto;
		margin: auto;
		padding: var(--space-6, 24px);
		border: 1px solid var(--border-default);
		border-radius: 12px;
		background: var(--surface-raised);
		color: var(--text-primary);
	}
	dialog::backdrop {
		background: rgb(15 23 32 / 40%);
	}
	header,
	footer {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 12px;
	}
	h2 {
		margin: 0;
		font-size: 1.25rem;
	}
	form,
	dl {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 12px;
		margin: 16px 0;
	}
	form button {
		justify-self: start;
	}
	label {
		display: grid;
		gap: 4px;
		min-width: 0;
		font-size: 0.875rem;
	}
	input {
		box-sizing: border-box;
		width: 100%;
		min-width: 0;
		padding: 8px;
		border: 1px solid var(--border-default);
		border-radius: 6px;
		background: var(--surface-default);
		color: var(--text-primary);
	}
	.family,
	.digest {
		grid-column: 1 / -1;
	}
	dt,
	p {
		color: var(--text-secondary);
		font-size: 0.875rem;
	}
	dd {
		margin: 0;
		font-weight: 600;
		overflow-wrap: anywhere;
	}
	.digest dd {
		font-family: monospace;
		font-size: 0.8125rem;
		font-weight: 400;
	}
	.export-preview {
		padding: 0 12px;
		border: 1px solid var(--border-default);
		border-radius: 8px;
		background: var(--surface-default);
	}
	.export-error {
		color: var(--danger-text);
	}
	footer {
		justify-content: flex-end;
		margin-top: 16px;
	}
	@media (max-width: 480px) {
		dialog {
			padding: var(--space-4, 16px);
		}
		form {
			grid-template-columns: minmax(0, 1fr);
		}
	}
</style>
