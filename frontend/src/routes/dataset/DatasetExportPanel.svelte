<script lang="ts">
	import { tick } from 'svelte';
	import { errorMessage } from '../_shared/api';
	import { t } from '../_shared/i18n';
	import {
		createAndWaitForSftExport,
		downloadSftExport,
		readSftExport,
		readSftExportPreview,
		type SftCandidateStatus,
		type SftExport,
		type SftExportFilters,
		type SftExportPreview
	} from '../_shared/trainingData';

	export let open: boolean;
	export let initialFrom: string;
	export let initialTo: string;
	export let initialFamily: string;
	export let initialStatus: SftCandidateStatus | undefined;
	export let initialIds: string[];
	export let onClose: () => void;
	export let onCompleted: () => void;

	const splits = ['train', 'validation', 'test'] as const;
	const statuses = ['ready', 'excluded', 'failed'] as const;
	let dialog: HTMLDialogElement;
	let completedFrom = '';
	let completedTo = '';
	let taskFamily = '';
	let status: SftCandidateStatus | '' = '';
	let candidateIds: string[] = [];
	let previewRequestToken = 0;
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
			.filter(Boolean),
		status: status || undefined,
		candidate_ids: candidateIds.length ? candidateIds : undefined
	};
	$: currentPreview = JSON.stringify(filters) === JSON.stringify(previewedFilters) ? preview : null;
	$: if (open && dialog) showPanel();

	function showPanel() {
		if (dialog.open) return;
		dialog.showModal();
		if (!run && !working) newExport();
	}

	async function loadPreview(selection: SftExportFilters) {
		const token = ++previewRequestToken;
		preview = null;
		previewLoading = false;
		error = '';
		if (
			selection.completed_from &&
			selection.completed_to &&
			selection.completed_from >= selection.completed_to
		) {
			error = $t('workspace.dataset.invalidRange');
			return;
		}
		previewLoading = true;
		try {
			const result = await readSftExportPreview(selection);
			if (token !== previewRequestToken) return;
			preview = result;
			previewedFilters = selection;
		} catch (err) {
			if (token === previewRequestToken) error = errorMessage(err);
		} finally {
			if (token === previewRequestToken) previewLoading = false;
		}
	}

	async function confirmExport() {
		if (!currentPreview?.exportable_count || !previewedFilters || working) return;
		working = true;
		error = '';
		try {
			run = await createAndWaitForSftExport(previewedFilters, (value) => (run = value));
			if (run.status === 'completed') onCompleted();
		} catch (err) {
			error = errorMessage(err);
		} finally {
			working = false;
		}
	}

	async function continueExport() {
		if (!run || working) return;
		working = true;
		error = '';
		try {
			if (run.status === 'completed') {
				await downloadSftExport(run.export_id);
			} else {
				run = await readSftExport(run.export_id);
				if (run.status === 'completed') onCompleted();
			}
		} catch (err) {
			error = errorMessage(err);
		} finally {
			working = false;
		}
	}

	function newExport(keepScope = false) {
		run = null;
		if (!keepScope) {
			completedFrom = initialFrom;
			completedTo = initialTo;
			taskFamily = initialFamily;
			status = initialStatus ?? '';
			candidateIds = [...initialIds];
		}
		preview = null;
		void tickPreview();
	}

	async function tickPreview() {
		await tick();
		await loadPreview(filters);
	}

	function dismissFromBackdrop(event: MouseEvent) {
		if (event.target !== dialog) return;
		const bounds = dialog.getBoundingClientRect();
		if (
			event.clientX < bounds.left ||
			event.clientX >= bounds.right ||
			event.clientY < bounds.top ||
			event.clientY >= bounds.bottom
		)
			dialog.close();
	}
</script>

<dialog
	id="dataset-export-dialog"
	bind:this={dialog}
	aria-labelledby="dataset-export-title"
	on:close={onClose}
	on:click={dismissFromBackdrop}
>
	<header>
		<h2 id="dataset-export-title">{$t('workspace.dataset.exportTitle')}</h2>
		<button class="btn btn--ghost btn--small" type="button" on:click={() => dialog.close()}>
			{$t('workspace.dataset.exportClose')}
		</button>
	</header>

	<div class="export-body">
		{#if !run}
			<form on:submit|preventDefault={() => void loadPreview(filters)}>
				<label>
					{$t('workspace.dataset.completedFrom')}
					<input type="datetime-local" bind:value={completedFrom} disabled={working} />
				</label>
				<label>
					{$t('workspace.dataset.completedTo')}
					<input type="datetime-local" bind:value={completedTo} disabled={working} />
				</label>
				<label>
					{$t('workspace.dataset.taskFamily')}
					<input
						bind:value={taskFamily}
						placeholder={$t('workspace.dataset.taskFamilyHint')}
						disabled={working}
					/>
				</label>
				<label>
					{$t('workspace.dataset.status')}
					<select bind:value={status} disabled={working}>
						<option value="">{$t('workspace.dataset.allStatuses')}</option>
						{#each statuses as value (value)}
							<option {value}>{$t('workspace.dataset.candidateStatuses.' + value)}</option>
						{/each}
					</select>
				</label>
				<p class="full">{$t('workspace.dataset.timeZone')}</p>
				{#if candidateIds.length}
					<p class="full">
						{$t('workspace.dataset.selectedScope', { count: candidateIds.length })}
					</p>
				{/if}
				<button
					class="btn btn--ghost btn--small"
					type="submit"
					disabled={previewLoading || working}
				>
					{$t('workspace.dataset.exportPreview')}
				</button>
			</form>

			{#if previewLoading}
				<p role="status">{$t('workspace.dataset.exportPreviewLoading')}</p>
			{:else if currentPreview}
				<section aria-label={$t('workspace.dataset.exportSelection')} class="export-preview">
					<p class="preview-total" role="status">
						{currentPreview.exportable_count
							? $t('workspace.dataset.exportConfirmHint', {
									count: currentPreview.exportable_count
								})
							: $t('workspace.dataset.exportEmpty')}
					</p>
					<p class="scope">
						{completedFrom || completedTo
							? $t('workspace.dataset.exportTimeScope', {
									from: completedFrom
										? new Date(completedFrom).toLocaleString()
										: $t('workspace.dataset.anyTime'),
									to: completedTo
										? new Date(completedTo).toLocaleString()
										: $t('workspace.dataset.anyTime')
								})
							: $t('workspace.dataset.anyTime')} ·
						{$t('workspace.dataset.exportFilterSummary', {
							family: filters.task_families.join(', ') || $t('workspace.dataset.allTaskFamilies'),
							status: status
								? $t('workspace.dataset.candidateStatuses.' + status)
								: $t('workspace.dataset.allStatuses')
						})}
					</p>
					<dl>
						{#each splits as split (split)}
							<div>
								<dt>{$t('workspace.dataset.exportSplits.' + split)}</dt>
								<dd>{currentPreview.split_counts[split]}</dd>
							</div>
						{/each}
						<div>
							<dt>{$t('workspace.dataset.exportSize')}</dt>
							<dd>{Math.ceil(currentPreview.estimated_bytes / 1024).toLocaleString()} KiB</dd>
						</div>
					</dl>
					{#if currentPreview.exportable_count}
						<p>{$t('workspace.dataset.exportFreezeDetails')}</p>
					{/if}
				</section>
			{/if}

			{#if working}<p role="status">{$t('workspace.dataset.exporting')}</p>{/if}
		{:else}
			<p role="status" class="run-status">{$t('workspace.dataset.exportStatuses.' + run.status)}</p>
			{#if run.status === 'completed'}
				<dl>
					<div>
						<dt>{$t('workspace.dataset.exportRows')}</dt>
						<dd>{run.row_count}</dd>
					</div>
					<div>
						<dt>{$t('workspace.dataset.exportExpires')}</dt>
						<dd>
							{run.download_expires_at
								? new Date(run.download_expires_at).toLocaleString()
								: $t('workspace.dataset.exportNoExpiry')}
						</dd>
					</div>
					{#if run.digest}
						<div class="full digest">
							<dt>SHA-256</dt>
							<dd>{run.digest}</dd>
						</div>
					{/if}
				</dl>
			{:else if run.status === 'failed'}
				<p role="alert">{$t('workspace.dataset.exportFailed')}</p>
			{:else}
				<p>{$t('workspace.dataset.exportWhileClosed')}</p>
			{/if}
		{/if}
		{#if error}<p class="export-error" role="alert">{error}</p>{/if}
	</div>
	<footer>
		{#if !run}
			<button
				class="btn btn--primary"
				type="button"
				on:click={confirmExport}
				disabled={working || previewLoading || !currentPreview?.exportable_count}
			>
				{$t('workspace.dataset.exportConfirm')}
			</button>
		{:else}
			{#if run.status === 'completed' || run.status === 'failed'}
				<button
					class="btn btn--ghost"
					type="button"
					on:click={() => newExport(run?.status === 'failed')}
					disabled={working}
				>
					{$t('workspace.dataset.exportNew')}
				</button>
			{/if}
			{#if run.status !== 'failed'}
				<button class="btn btn--primary" type="button" on:click={continueExport} disabled={working}>
					{$t(
						run.status === 'completed'
							? 'workspace.dataset.exportDownload'
							: 'workspace.dataset.exportCheckStatus'
					)}
				</button>
			{/if}
		{/if}
	</footer>
</dialog>

<style>
	dialog {
		width: min(36rem, calc(100% - 2rem));
		max-height: calc(100dvh - 2rem);
		overflow: hidden;
		margin: auto;
		padding: 0;
		border: 1px solid var(--border-default);
		border-radius: var(--radius-lg);
		background: linear-gradient(var(--surface-card), var(--surface-card)), var(--bg-page);
		color: var(--text-primary);
	}
	dialog[open] {
		display: flex;
		flex-direction: column;
	}
	.export-body {
		min-height: 0;
		overflow-y: auto;
		overscroll-behavior: contain;
		padding: 0 var(--space-6) var(--space-3);
	}
	dialog::backdrop {
		background: rgb(11 20 36 / 55%);
	}
	header,
	footer {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: var(--space-3);
		padding: var(--space-3) var(--space-6);
	}
	h2 {
		margin: 0;
		font-size: 1.25rem;
		font-weight: 650;
	}
	form,
	dl {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: var(--space-3);
		margin: var(--space-4) 0;
	}
	form button {
		justify-self: start;
	}
	label {
		display: grid;
		gap: var(--space-1);
		min-width: 0;
		font-size: 0.875rem;
	}
	input,
	select {
		width: 100%;
		min-width: 0;
		min-height: 40px;
		padding: var(--space-2);
		border: 1px solid var(--border-strong);
		border-radius: var(--radius-sm);
		background: var(--bg-subtle);
		color: var(--text-primary);
	}
	.full {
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
		font-size: 0.875rem;
		font-weight: 400;
	}
	.export-preview {
		display: grid;
		gap: var(--space-2);
		padding: var(--space-3);
		border-radius: var(--radius-md);
		background: var(--bg-subtle);
	}
	.export-preview dl {
		margin: 0;
	}
	.preview-total,
	.run-status {
		color: var(--text-primary);
		font-weight: 650;
	}
	.run-status {
		margin-top: var(--space-4);
	}
	.scope {
		overflow-wrap: anywhere;
	}
	.export-error {
		margin-top: var(--space-3);
		color: var(--danger-text);
	}
	footer {
		justify-content: flex-end;
		flex-wrap: wrap;
		border-top: 1px solid var(--border-default);
	}
	@media (max-width: 480px) {
		header,
		.export-body,
		footer {
			padding-inline: var(--space-4);
		}
		form {
			grid-template-columns: minmax(0, 1fr);
		}
		input,
		select {
			font-size: 1rem;
		}
	}
</style>
