<script lang="ts">
	import { onMount } from 'svelte';
	import { errorMessage } from '../_shared/api';
	import {
		createSftExport,
		downloadSftExport,
		listSftCandidates,
		type SftCandidate,
		type SftCandidateFilters
	} from '../_shared/trainingData';
	import { t } from '../_shared/i18n';

	const PAGE_SIZE = 25;
	let candidates: SftCandidate[] = [];
	let totalCount = 0;
	let offset = 0;
	let loading = false;
	let error = '';
	let completedFrom = '';
	let completedTo = '';
	let taskFamily = '';
	let status: SftCandidateFilters['status'] | '' = '';
	let requestToken = 0;
	let exporting = false;
	let exportError = '';

	$: pageStart = totalCount ? offset + 1 : 0;
	$: pageEnd = Math.min(offset + PAGE_SIZE, totalCount);
	$: hasPrevious = offset > 0;
	$: hasNext = offset + PAGE_SIZE < totalCount;
	onMount(() => {
		void loadCandidates();
	});

	function isoDate(value: string) {
		return value ? new Date(value).toISOString() : undefined;
	}

	function filters(): SftCandidateFilters {
		const families = taskFamily
			.split(',')
			.map((value) => value.trim())
			.filter(Boolean);
		return {
			completed_from: isoDate(completedFrom),
			completed_to: isoDate(completedTo),
			task_families: families,
			status: status || undefined,
			offset,
			limit: PAGE_SIZE
		};
	}

	async function loadCandidates() {
		const token = ++requestToken;
		loading = true;
		error = '';
		try {
			const result = await listSftCandidates(filters());
			if (token !== requestToken) return;
			candidates = result.items;
			totalCount = result.total_count;
			offset = result.offset;
		} catch (err) {
			if (token === requestToken) {
				candidates = [];
				totalCount = 0;
				error = errorMessage(err);
			}
		} finally {
			if (token === requestToken) loading = false;
		}
	}

	function applyFilters() {
		offset = 0;
		void loadCandidates();
	}

	function clearFilters() {
		completedFrom = '';
		completedTo = '';
		taskFamily = '';
		status = '';
		offset = 0;
		void loadCandidates();
	}

	async function exportDataset() {
		exporting = true;
		exportError = '';
		try {
			const exportRun = await createSftExport(filters());
			await downloadSftExport(exportRun.export_id);
		} catch (err) {
			exportError = errorMessage(err);
		} finally {
			exporting = false;
		}
	}

	function previousPage() {
		if (!hasPrevious || loading) return;
		offset = Math.max(0, offset - PAGE_SIZE);
		void loadCandidates();
	}

	function nextPage() {
		if (!hasNext || loading) return;
		offset += PAGE_SIZE;
		void loadCandidates();
	}

	function formatDate(value: string) {
		return new Date(value).toLocaleString();
	}

	function formatJson(value: unknown) {
		if (value === null || value === undefined) return '—';
		return JSON.stringify(value);
	}
</script>

<svelte:head><title>{$t('workspace.dataset.title')}</title></svelte:head>

<section class="dataset-page" aria-labelledby="dataset-title">
	<header class="page-heading">
		<div>
			<p class="eyebrow">{$t('workspace.dataset.eyebrow')}</p>
			<h2 id="dataset-title">{$t('workspace.dataset.title')}</h2>
			<p>{$t('workspace.dataset.description')}</p>
		</div>
		<div class="header-actions">
			<div class="dataset-version">{$t('workspace.dataset.version')}: <strong>sft-v1</strong></div>
			<button
				class="btn btn--primary"
				type="button"
				on:click={exportDataset}
				disabled={exporting || loading}
			>
				{exporting ? $t('workspace.dataset.exporting') : $t('workspace.dataset.export')}
			</button>
		</div>
	</header>
	{#if exportError}<div class="status status--error" role="alert">{exportError}</div>{/if}

	<form class="filters" on:submit|preventDefault={applyFilters}>
		<label>
			<span>{$t('workspace.dataset.completedFrom')}</span>
			<input type="datetime-local" bind:value={completedFrom} />
		</label>
		<label>
			<span>{$t('workspace.dataset.completedTo')}</span>
			<input type="datetime-local" bind:value={completedTo} />
		</label>
		<label>
			<span>{$t('workspace.dataset.taskFamily')}</span>
			<input bind:value={taskFamily} placeholder={$t('workspace.dataset.taskFamilyHint')} />
		</label>
		<label>
			<span>{$t('workspace.dataset.status')}</span>
			<select bind:value={status}>
				<option value="">{$t('workspace.dataset.allStatuses')}</option>
				<option value="ready">ready</option>
				<option value="excluded">excluded</option>
				<option value="failed">failed</option>
			</select>
		</label>
		<div class="filter-actions">
			<button class="btn btn--primary" type="submit" disabled={loading}
				>{$t('workspace.dataset.apply')}</button
			>
			<button class="btn btn--ghost" type="button" on:click={clearFilters} disabled={loading}
				>{$t('workspace.dataset.clear')}</button
			>
		</div>
	</form>

	{#if error}
		<div class="status status--error" role="alert">{error}</div>
	{:else if loading}
		<div class="dataset-loading" role="status" aria-busy="true">
			{$t('workspace.dataset.loading')}
		</div>
	{:else if !candidates.length}
		<div class="dataset-empty" role="status">
			<h3>{$t('workspace.dataset.emptyTitle')}</h3>
			<p>{$t('workspace.dataset.emptyDescription')}</p>
		</div>
	{:else}
		<div class="table-shell">
			<table>
				<thead>
					<tr>
						<th>{$t('workspace.dataset.completedAt')}</th>
						<th>{$t('workspace.dataset.taskFamily')}</th>
						<th>{$t('workspace.dataset.feedback')}</th>
						<th>{$t('workspace.dataset.annotation')}</th>
						<th>{$t('workspace.dataset.decision')}</th>
						<th>{$t('workspace.dataset.split')}</th>
					</tr>
				</thead>
				<tbody>
					{#each candidates as candidate (candidate.candidate_id)}
						<tr>
							<td
								><time datetime={candidate.completed_at}>{formatDate(candidate.completed_at)}</time
								></td
							>
							<td>{candidate.task_family || '—'}</td>
							<td><span class="json-value">{formatJson(candidate.feedback)}</span></td>
							<td><span class="json-value">{formatJson(candidate.annotation)}</span></td>
							<td><span class="json-value">{formatJson(candidate.decision)}</span></td>
							<td><span class={`split split--${candidate.split}`}>{candidate.split}</span></td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}

	<footer class="pagination">
		<span
			>{$t('workspace.dataset.pageRange', {
				start: pageStart,
				end: pageEnd,
				total: totalCount
			})}</span
		>
		<div>
			<button
				class="btn btn--ghost btn--small"
				type="button"
				on:click={previousPage}
				disabled={!hasPrevious || loading}
			>
				{$t('workspace.dataset.previous')}
			</button>
			<button
				class="btn btn--ghost btn--small"
				type="button"
				on:click={nextPage}
				disabled={!hasNext || loading}
			>
				{$t('workspace.dataset.next')}
			</button>
		</div>
	</footer>
</section>

<style>
	.dataset-page {
		display: grid;
		gap: 20px;
	}
	.page-heading {
		display: flex;
		justify-content: space-between;
		align-items: flex-start;
		gap: 20px;
		padding-bottom: 16px;
		border-bottom: 1px solid var(--border-default);
	}
	h2,
	h3,
	p {
		margin: 0;
	}
	.page-heading p:last-child {
		max-width: 720px;
		margin-top: 6px;
		color: var(--text-secondary);
	}
	.eyebrow {
		color: var(--text-secondary);
		font-size: 12px;
		text-transform: uppercase;
		letter-spacing: 0.08em;
	}
	.dataset-version {
		color: var(--text-secondary);
		font-size: 13px;
		white-space: nowrap;
	}
	.header-actions {
		display: grid;
		justify-items: end;
		gap: 10px;
	}
	.filters {
		display: flex;
		flex-wrap: wrap;
		align-items: end;
		gap: 12px;
		padding: 16px;
		border: 1px solid var(--border-default);
		border-radius: 8px;
		background: var(--surface-raised);
	}
	.filters label {
		display: grid;
		gap: 5px;
		min-width: 170px;
		color: var(--text-secondary);
		font-size: 12px;
	}
	.filters input,
	.filters select {
		min-height: 36px;
		padding: 7px 9px;
		border: 1px solid var(--border-default);
		border-radius: 5px;
		background: var(--surface-default);
		color: var(--text-primary);
		font: inherit;
	}
	.filter-actions {
		display: flex;
		gap: 8px;
	}
	.dataset-loading,
	.dataset-empty {
		padding: 48px 20px;
		border: 1px dashed var(--border-default);
		border-radius: 8px;
		text-align: center;
	}
	.dataset-empty p {
		margin-top: 6px;
		color: var(--text-secondary);
	}
	.table-shell {
		overflow-x: auto;
		border: 1px solid var(--border-default);
		border-radius: 8px;
		background: var(--surface-raised);
	}
	table {
		width: 100%;
		border-collapse: collapse;
		min-width: 820px;
	}
	th,
	td {
		padding: 12px 14px;
		border-bottom: 1px solid var(--border-default);
		text-align: left;
		vertical-align: top;
	}
	th {
		color: var(--text-secondary);
		font-size: 12px;
		font-weight: 600;
	}
	td {
		font-size: 13px;
	}
	tbody tr:last-child td {
		border-bottom: 0;
	}
	.json-value {
		display: block;
		max-width: 250px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		color: var(--text-secondary);
		font-family: var(--font-mono, monospace);
		font-size: 12px;
	}
	.split {
		font-weight: 600;
	}
	.split--test {
		color: var(--text-accent);
	}
	.split--validation {
		color: var(--text-warning);
	}
	.split--train {
		color: var(--text-success);
	}
	.pagination {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 12px;
		color: var(--text-secondary);
		font-size: 13px;
	}
	.pagination > div {
		display: flex;
		gap: 8px;
	}
	@media (max-width: 720px) {
		.page-heading,
		.pagination {
			flex-direction: column;
			align-items: stretch;
		}
		.header-actions {
			justify-items: stretch;
		}
		.dataset-version {
			white-space: normal;
		}
		.filter-actions {
			width: 100%;
		}
		.filter-actions button {
			flex: 1;
		}
	}
</style>
