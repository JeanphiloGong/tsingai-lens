<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { tick } from 'svelte';
	import { errorMessage } from '../_shared/api';
	import {
		createSftExport,
		downloadSftExport,
		listSftCandidates,
		readSftCandidate,
		type SftCandidate,
		type SftCandidateDetail,
		type SftCandidateFilters,
		type SftSummary
	} from '../_shared/trainingData';
	import { t } from '../_shared/i18n';
	import { permissionState } from '../_shared/permissions';

	const PAGE_SIZE = 25;
	let candidates: SftCandidate[] = [];
	let summary: SftSummary | null = null;
	let totalCount = 0;
	let offset = 0;
	let loading = false;
	let error = '';
	let completedFrom = '';
	let completedTo = '';
	let taskFamily = '';
	let status: SftCandidateFilters['status'] | '' = '';
	let listRequestToken = 0;
	let detailRequestToken = 0;
	let exporting = false;
	let exportError = '';
	let hasLoaded = false;
	let accessRedirected = false;
	let selectedCandidateId: string | null = null;
	let selectedCandidate: SftCandidateDetail | null = null;
	let detailLoading = false;
	let detailError = '';
	let detailCloseButton: HTMLButtonElement | undefined;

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
		const token = ++listRequestToken;
		loading = true;
		error = '';
		try {
			const result = await listSftCandidates(filters());
			if (token !== listRequestToken) return;
			candidates = result.items;
			summary = result.summary;
			totalCount = result.total_count;
			offset = result.offset;
		} catch (err) {
			if (token === listRequestToken) {
				candidates = [];
				summary = null;
				totalCount = 0;
				error = errorMessage(err);
			}
		} finally {
			if (token === listRequestToken) loading = false;
		}
	}

	async function openCandidate(candidateId: string) {
		if (!candidateId.trim()) return;
		const token = ++detailRequestToken;
		selectedCandidateId = candidateId;
		selectedCandidate = null;
		detailLoading = true;
		detailError = '';
		await tick();
		if (token !== detailRequestToken) return;
		detailCloseButton?.focus();
		try {
			const detail = await readSftCandidate(candidateId);
			if (token !== detailRequestToken) return;
			selectedCandidate = detail;
		} catch (err) {
			if (token === detailRequestToken) detailError = errorMessage(err);
		} finally {
			if (token === detailRequestToken) detailLoading = false;
		}
	}

	function closeCandidate() {
		detailRequestToken += 1;
		selectedCandidateId = null;
		selectedCandidate = null;
		detailLoading = false;
		detailError = '';
	}

	function retryCandidate() {
		if (selectedCandidateId) void openCandidate(selectedCandidateId);
	}

	function handleCandidateKeydown(event: KeyboardEvent, candidateId: string) {
		if (event.key !== 'Enter' && event.key !== ' ') return;
		event.preventDefault();
		void openCandidate(candidateId);
	}

	function handleWindowKeydown(event: KeyboardEvent) {
		if (event.key === 'Escape' && selectedCandidateId) closeCandidate();
	}

	function artifactText(artifact: Record<string, unknown>, key: string) {
		const value = artifact[key];
		return typeof value === 'string' ? value : '';
	}

	function citationText(citation: Record<string, unknown>, key: string) {
		const value = citation[key];
		return typeof value === 'string' ? value : '';
	}

	function artifactHref(value: string) {
		return value.startsWith('/api/') ? value : resolve(value as `/workspaces/${string}`);
	}

	function applyFilters() {
		closeCandidate();
		offset = 0;
		void loadCandidates();
	}

	function clearFilters() {
		closeCandidate();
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
		closeCandidate();
		offset = Math.max(0, offset - PAGE_SIZE);
		void loadCandidates();
	}

	function nextPage() {
		if (!hasNext || loading) return;
		closeCandidate();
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

<svelte:window on:keydown={handleWindowKeydown} />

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
	<div class="dataset-summary" aria-label={$t('workspace.dataset.summaryLabel')}>
		<div>
			<span>{$t('workspace.dataset.waiting')}</span>
			<strong>{summary?.waiting_count ?? '—'}</strong>
		</div>
		<div>
			<span>{$t('workspace.dataset.processed')}</span>
			<strong>{summary?.processed_count ?? '—'}</strong>
		</div>
		<div>
			<span>{$t('workspace.dataset.failed')}</span>
			<strong>{summary?.failed_count ?? '—'}</strong>
		</div>
		<div>
			<span>{$t('workspace.dataset.exportable')}</span>
			<strong>{summary?.exportable_count ?? '—'}</strong>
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
						<tr
							class="candidate-row"
							class:selected={selectedCandidateId === candidate.candidate_id}
							role="button"
							tabindex="0"
							aria-expanded={selectedCandidateId === candidate.candidate_id}
							aria-label={`${candidate.candidate_id} · ${$t('workspace.dataset.openDetails')}`}
							on:click={() => void openCandidate(candidate.candidate_id)}
							on:keydown={(event) => handleCandidateKeydown(event, candidate.candidate_id)}
						>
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

{#if selectedCandidateId}
	<button
		class="drawer-backdrop"
		type="button"
		aria-label={$t('workspace.dataset.closeDetails')}
		on:click={closeCandidate}
	></button>
	<dialog
		open
		class="candidate-drawer"
		aria-modal="true"
		aria-labelledby="candidate-drawer-title"
		aria-busy={detailLoading}
	>
		<header class="drawer-header">
			<div>
				<p class="eyebrow">{$t('workspace.dataset.detailsEyebrow')}</p>
				<h2 id="candidate-drawer-title">
					{selectedCandidate?.candidate_id ?? selectedCandidateId}
				</h2>
			</div>
			<button
				class="btn btn--ghost btn--small"
				type="button"
				bind:this={detailCloseButton}
				on:click={closeCandidate}
			>
				{$t('workspace.dataset.closeDetails')}
			</button>
		</header>

		{#if detailLoading}
			<div class="drawer-state" role="status">
				<span class="drawer-spinner" aria-hidden="true"></span>
				<p>{$t('workspace.dataset.detailsLoading')}</p>
			</div>
		{:else if detailError}
			<div class="drawer-state drawer-state--error" role="alert">
				<p>{$t('workspace.dataset.detailsError')}</p>
				<small>{detailError}</small>
				<button class="btn btn--primary btn--small" type="button" on:click={retryCandidate}>
					{$t('workspace.dataset.retryDetails')}
				</button>
			</div>
		{:else if selectedCandidate}
			<div class="drawer-content">
				<section class="detail-section" aria-labelledby="candidate-messages-title">
					<div class="detail-section-heading">
						<h3 id="candidate-messages-title">{$t('workspace.dataset.messages')}</h3>
						<span>{selectedCandidate.processing_state}</span>
					</div>
					{#if selectedCandidate.messages.length}
						<div class="detail-messages">
							{#each selectedCandidate.messages as message (message.message_id)}
								<article class:detail-message--assistant={message.role === 'assistant'} class="detail-message">
									<div class="detail-message-meta">
										<strong>{message.role}</strong>
										<time datetime={message.created_at}>{formatDate(message.created_at)}</time>
									</div>
									<p>{message.content}</p>
								</article>
							{/each}
						</div>
					{:else}
						<p class="detail-muted">{$t('workspace.dataset.noMessages')}</p>
					{/if}
				</section>

				<section class="detail-section" aria-labelledby="candidate-operations-title">
					<div class="detail-section-heading">
						<h3 id="candidate-operations-title">{$t('workspace.dataset.operations')}</h3>
						<span>{selectedCandidate.operations.length}</span>
					</div>
					{#if selectedCandidate.operations.length}
						<div class="detail-operations">
							{#each selectedCandidate.operations as operation (operation.operation_id)}
								<details class="detail-operation">
									<summary>
										<strong>{operation.name}</strong>
										<span class:operation-failed={operation.status === 'failed'}>{operation.status}</span>
									</summary>
									{#if operation.summary}<p>{operation.summary}</p>{/if}
									{#if operation.safe_output}<p class="operation-output">{operation.safe_output}</p>{/if}
									{#if operation.artifacts.length}
										<ul class="operation-artifacts">
											{#each operation.artifacts as artifact (String(artifact.artifact_id))}
												<li>
													{#if typeof artifact.href === 'string'}
														<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- Backend validates this internal artifact URL. -->
														<a href={artifactHref(artifact.href)}>
															{artifactText(artifact, 'title') || artifactText(artifact, 'kind') || $t('workspace.dataset.artifact')}
														</a>
													{:else}
														<span>{artifactText(artifact, 'title') || artifactText(artifact, 'kind') || $t('workspace.dataset.artifact')}</span>
													{/if}
												</li>
											{/each}
										</ul>
									{/if}
								</details>
							{/each}
						</div>
					{:else}
						<p class="detail-muted">{$t('workspace.dataset.noOperations')}</p>
					{/if}
				</section>

				<section class="detail-section" aria-labelledby="candidate-citations-title">
					<div class="detail-section-heading">
						<h3 id="candidate-citations-title">{$t('workspace.dataset.citations')}</h3>
						<span>{selectedCandidate.citations.length}</span>
					</div>
					{#if selectedCandidate.citations.length}
						<ul class="citation-list">
							{#each selectedCandidate.citations as citation, index (String(citation.source_ref ?? index))}
								<li>
									{#if citationText(citation, 'href')}
																<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- Backend validates this internal citation URL. -->
										<a href={artifactHref(citationText(citation, 'href'))}>
											{citationText(citation, 'document_title') || citationText(citation, 'source_ref') || `${$t('workspace.dataset.citation')} ${index + 1}`}
										</a>
									{:else}
										<span>{citationText(citation, 'source_ref') || `${$t('workspace.dataset.citation')} ${index + 1}`}</span>
									{/if}
								</li>
							{/each}
						</ul>
					{:else}
						<p class="detail-muted">{$t('workspace.dataset.noCitations')}</p>
					{/if}
				</section>
			</div>
		{:else}
			<div class="drawer-state" role="status">
				<p>{$t('workspace.dataset.noDetails')}</p>
			</div>
		{/if}
	</dialog>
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
		display: grid;
		grid-template-columns: repeat(4, minmax(0, 1fr));
		gap: 12px;
	}
	.dataset-summary > div {
		display: grid;
		gap: 4px;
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
	.candidate-row {
		cursor: pointer;
		outline: none;
		transition: background-color var(--motion-fast) var(--ease-standard);
	}
	.candidate-row:hover,
	.candidate-row:focus-visible,
	.candidate-row.selected {
		background: color-mix(in srgb, var(--surface-accent, #e8f0f5) 45%, transparent);
	}
	.candidate-row:focus-visible {
		box-shadow: inset var(--focus-ring, 0 0 0 2px var(--text-accent));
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
	.drawer-backdrop {
		position: fixed;
		inset: 0;
		z-index: 20;
		border: 0;
		background: rgb(15 23 32 / 24%);
		cursor: pointer;
	}
	.candidate-drawer {
		position: fixed;
		top: 0;
		right: 0;
		bottom: 0;
		z-index: 21;
		display: flex;
		width: min(480px, 100vw);
		max-width: none;
		margin: 0;
		padding: 0;
		flex-direction: column;
		border: 0;
		border-left: 1px solid var(--border-default);
		background: var(--surface-default);
		box-shadow: -18px 0 48px rgb(24 39 58 / 18%);
		color: var(--text-primary);
	}
	.drawer-header {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 16px;
		padding: 22px 24px;
		border-bottom: 1px solid var(--border-default);
		background: var(--surface-raised);
	}
	.drawer-header h2 {
		margin-top: 6px;
		font-size: 18px;
		word-break: break-word;
	}
	.drawer-content {
		display: grid;
		gap: 24px;
		overflow-y: auto;
		padding: 22px 24px 36px;
	}
	.drawer-state {
		display: grid;
		justify-items: start;
		gap: 12px;
		padding: 32px 24px;
		color: var(--text-secondary);
	}
	.drawer-state--error {
		color: var(--text-danger, var(--text-primary));
	}
	.drawer-state small {
		color: var(--text-secondary);
		word-break: break-word;
	}
	.drawer-spinner {
		width: 18px;
		height: 18px;
		border: 2px solid var(--border-default);
		border-top-color: var(--text-accent);
		border-radius: 50%;
		animation: dataset-spin 700ms linear infinite;
	}
	.detail-section {
		display: grid;
		gap: 10px;
	}
	.detail-section-heading {
		display: flex;
		align-items: baseline;
		justify-content: space-between;
		gap: 12px;
	}
	.detail-section-heading h3 {
		font-size: 14px;
	}
	.detail-section-heading > span {
		color: var(--text-secondary);
		font-size: 12px;
	}
	.detail-messages,
	.detail-operations {
		display: grid;
		gap: 8px;
	}
	.detail-message {
		display: grid;
		gap: 8px;
		padding: 12px 14px;
		border: 1px solid var(--border-default);
		border-radius: 10px;
		background: var(--surface-raised);
	}
	.detail-message--assistant {
		border-color: color-mix(in srgb, var(--text-accent) 28%, var(--border-default));
		background: color-mix(in srgb, var(--surface-accent, #e8f0f5) 45%, var(--surface-raised));
	}
	.detail-message-meta {
		display: flex;
		align-items: baseline;
		justify-content: space-between;
		gap: 10px;
		color: var(--text-secondary);
		font-size: 11px;
		text-transform: uppercase;
		letter-spacing: 0.06em;
	}
	.detail-message p,
	.detail-operation p {
		margin: 0;
		white-space: pre-wrap;
		word-break: break-word;
		font-size: 13px;
		line-height: 1.55;
	}
	.detail-operation {
		border: 1px solid var(--border-default);
		border-radius: 9px;
		background: var(--surface-raised);
	}
	.detail-operation summary {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 10px;
		padding: 10px 12px;
		cursor: pointer;
		font-size: 12px;
	}
	.detail-operation summary > span {
		color: var(--text-success, var(--text-secondary));
		font-size: 11px;
		text-transform: uppercase;
	}
	.detail-operation summary > span.operation-failed {
		color: var(--text-danger, var(--text-secondary));
	}
	.detail-operation > p,
	.operation-artifacts {
		margin: 0 12px 10px;
	}
	.operation-output {
		padding-top: 8px;
		border-top: 1px solid var(--border-default);
		color: var(--text-secondary);
	}
	.operation-artifacts,
	.citation-list {
		display: grid;
		gap: 6px;
		padding-left: 18px;
		font-size: 12px;
	}
	.operation-artifacts a,
	.citation-list a {
		color: var(--text-accent);
		text-decoration: none;
	}
	.operation-artifacts a:hover,
	.operation-artifacts a:focus-visible,
	.citation-list a:hover,
	.citation-list a:focus-visible {
		text-decoration: underline;
	}
	.detail-muted {
		margin: 0;
		color: var(--text-secondary);
		font-size: 13px;
	}
	@keyframes dataset-spin {
		to {
			transform: rotate(360deg);
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.candidate-row,
		.drawer-spinner {
			animation: none;
			transition: none;
		}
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
			grid-template-columns: repeat(2, minmax(0, 1fr));
		}
		.filter-actions {
			width: 100%;
		}
		.filter-actions button {
			flex: 1;
		}
		.drawer-header,
		.drawer-content {
			padding-left: 18px;
			padding-right: 18px;
		}
	}
	@media (max-width: 380px) {
		.dataset-summary {
			grid-template-columns: 1fr;
		}
	}
</style>
