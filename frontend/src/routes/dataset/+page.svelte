<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { errorMessage } from '../_shared/api';
	import {
		createSftExport,
		downloadSftExport,
		listSftCandidates,
		type SftCandidate,
		type SftCandidateFilters
	} from '../_shared/trainingData';
	import { t } from '../_shared/i18n';
	import { permissionState } from '../_shared/permissions';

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
	let hasLoaded = false;
	let accessRedirected = false;

	$: permissionsReady = $permissionState.status !== 'loading';
	$: canReadDataset =
		$permissionState.status === 'ready' &&
		$permissionState.codes.includes('training_data.read');
	$: if (permissionsReady && !canReadDataset && !accessRedirected) {
		accessRedirected = true;
		void goto(resolve('/'), { replaceState: true });
	}
	$: if (permissionsReady && canReadDataset && !hasLoaded) {
		hasLoaded = true;
		void loadCandidates();
	}

	$: pageStart = totalCount ? offset + 1 : 0;
	$: pageEnd = Math.min(offset + PAGE_SIZE, totalCount);
	$: hasPrevious = offset > 0;
	$: hasNext = offset + PAGE_SIZE < totalCount;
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
		if (!canReadDataset) return;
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

	function annotationSummary(candidate: SftCandidate) {
		const annotation = candidate.annotation;
		if (!annotation) return $t('workspace.dataset.pending');
		const satisfaction = typeof annotation.satisfaction === 'string' ? annotation.satisfaction : '';
		const family = typeof annotation.task_family === 'string' ? annotation.task_family : '';
		return [satisfaction, family].filter(Boolean).join(' · ') || $t('workspace.dataset.ready');
	}

	function decisionSummary(candidate: SftCandidate) {
		const decision = candidate.decision;
		if (!decision) return $t('workspace.dataset.pending');
		return typeof decision.status === 'string' ? decision.status : $t('workspace.dataset.pending');
	}
</script>

<svelte:head><title>{$t('workspace.dataset.title')}</title></svelte:head>

{#if !permissionsReady}
	<section class="dataset-access-state" aria-live="polite">
		<div class="state-mark">•••</div>
		<p class="eyebrow">{$t('workspace.dataset.eyebrow')}</p>
		<h2>{$t('workspace.dataset.permissionLoading')}</h2>
	</section>
{:else if !canReadDataset}
	<section class="dataset-access-state" aria-live="polite">
		<div class="state-mark">×</div>
		<p class="eyebrow">{$t('workspace.dataset.eyebrow')}</p>
		<h2>{$t('workspace.dataset.permissionDenied')}</h2>
		<p>{$t('workspace.dataset.permissionDeniedDescription')}</p>
	</section>
{:else}
<section class="dataset-page" aria-labelledby="dataset-title">
	<header class="page-heading">
		<div class="heading-copy">
			<p class="eyebrow">{$t('workspace.dataset.eyebrow')}</p>
			<h2 id="dataset-title">{$t('workspace.dataset.title')}</h2>
			<p>{$t('workspace.dataset.description')}</p>
		</div>
		<div class="header-actions">
			<div class="dataset-version"><span>{$t('workspace.dataset.version')}</span><strong>sft-v1</strong></div>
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
	<div class="dataset-summary">
		<div>
			<span>{$t('workspace.dataset.totalCandidates')}</span>
			<strong>{totalCount}</strong>
		</div>
		<div>
			<span>{$t('workspace.dataset.pageSummary')}</span>
			<strong>{pageStart}–{pageEnd}</strong>
		</div>
	</div>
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
						<td><span class="value-chip">{candidate.feedback.length ? `${candidate.feedback.length} ${$t('workspace.dataset.feedbackItems')}` : $t('workspace.dataset.noFeedback')}</span></td>
						<td><span class="value-chip">{annotationSummary(candidate)}</span></td>
						<td><span class="value-chip value-chip--decision">{decisionSummary(candidate)}</span></td>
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
{/if}

<style>
	.dataset-access-state {
		max-width: 620px;
		margin: 12vh auto;
		padding: 48px;
		border: 1px solid var(--border-default);
		border-radius: 20px;
		background: linear-gradient(145deg, var(--surface-raised), var(--surface-default));
		box-shadow: 0 18px 50px rgb(24 39 58 / 8%);
		text-align: center;
	}
	.dataset-access-state h2 {
		margin: 8px 0;
	}
	.dataset-access-state p:last-child {
		margin: 0;
		color: var(--text-secondary);
	}
	.state-mark {
		display: grid;
		place-items: center;
		width: 52px;
		height: 52px;
		margin: 0 auto 20px;
		border-radius: 16px;
		background: var(--surface-accent, #e8f0f5);
		color: var(--text-accent);
		font-size: 24px;
		font-weight: 700;
	}
	.dataset-page {
		display: grid;
		gap: 18px;
		max-width: 1280px;
		margin: 0 auto;
	}
	.page-heading {
		display: flex;
		justify-content: space-between;
		align-items: flex-start;
		gap: 20px;
		padding-bottom: 16px;
		border-bottom: 1px solid var(--border-default);
		background: radial-gradient(circle at 0% 0%, rgb(61 126 137 / 12%), transparent 42%);
	}
	.heading-copy h2 {
		margin-top: 8px;
		font-size: clamp(28px, 4vw, 42px);
		letter-spacing: -0.04em;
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
		display: grid;
		gap: 3px;
		padding: 10px 14px;
		border: 1px solid var(--border-default);
		border-radius: 12px;
		background: var(--surface-default);
		color: var(--text-secondary);
		font-size: 12px;
		white-space: nowrap;
	}
	.dataset-version strong {
		color: var(--text-primary);
		font-size: 16px;
	}
	.dataset-summary {
		display: flex;
		gap: 12px;
	}
	.dataset-summary > div {
		display: grid;
		gap: 4px;
		min-width: 150px;
		padding: 14px 16px;
		border: 1px solid var(--border-default);
		border-radius: 14px;
		background: var(--surface-raised);
	}
	.dataset-summary span {
		color: var(--text-secondary);
		font-size: 12px;
	}
	.dataset-summary strong {
		font-size: 22px;
		letter-spacing: -0.03em;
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
		border-radius: 14px;
		background: var(--surface-raised);
		box-shadow: 0 8px 22px rgb(24 39 58 / 5%);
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
	.value-chip {
		display: block;
		max-width: 260px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		padding: 5px 8px;
		border: 1px solid var(--border-default);
		border-radius: 999px;
		background: var(--surface-default);
		color: var(--text-secondary);
		font-size: 12px;
	}
	.value-chip--decision {
		color: var(--text-primary);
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
		.dataset-summary {
			flex-direction: column;
		}
		.filter-actions {
			width: 100%;
		}
		.filter-actions button {
			flex: 1;
		}
	}
</style>
