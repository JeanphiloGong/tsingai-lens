<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/stores';
	import { ArrowDown, ArrowUp } from '@lucide/svelte';
	import { afterUpdate, tick } from 'svelte';
	import { SvelteURL } from 'svelte/reactivity';
	import { errorMessage } from '../_shared/api';
	import {
		listSftCandidates,
		readSftCandidate,
		type SftCandidate,
		type SftCandidateDetail,
		type SftCandidateFilters,
		type SftCandidateStatus,
		type SftSummary
	} from '../_shared/trainingData';
	import { t } from '../_shared/i18n';
	import { permissionState } from '../_shared/permissions';
	import DatasetExportPanel from './DatasetExportPanel.svelte';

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
	let status: SftCandidateStatus | '' = '';
	let sort: NonNullable<SftCandidateFilters['sort']> = 'oldest';
	let appliedSearch: string | undefined;
	let appliedFilters: SftCandidateFilters = {};
	let selectedIds: string[] = [];
	let filterError = '';
	const statuses = ['ready', 'excluded', 'failed'] as const;
	let listRequestToken = 0;
	let detailRequestToken = 0;
	let exportPanelOpen = false;
	let accessRedirected = false;
	let selectedCandidateId: string | null = null;
	let selectedCandidate: SftCandidateDetail | null = null;
	let detailLoading = false;
	let detailError = '';
	let detailDialog: HTMLDialogElement | undefined;
	let detailCloseButton: HTMLButtonElement | undefined;
	let detailTriggerId = '';
	let pendingDetailFocusId = '';

	$: permissionsReady = $permissionState.status !== 'loading';
	$: canReadDataset =
		$permissionState.status === 'ready' && $permissionState.codes.includes('training_data.read');
	$: canExportDataset = canReadDataset && $permissionState.codes.includes('training_data.export');
	$: if (!canExportDataset && $permissionState.status === 'ready') exportPanelOpen = false;
	$: if (permissionsReady && !canReadDataset && !accessRedirected) {
		accessRedirected = true;
		void goto(resolve('/'), { replaceState: true });
	}
	$: if (canReadDataset && $page.url.search !== appliedSearch) restoreFilters($page.url);
	$: detailIndex = candidates.findIndex(
		(candidate) => candidate.candidate_id === selectedCandidateId
	);
	$: detailRow = candidates[detailIndex];
	afterUpdate(() => {
		if (!canReadDataset || loading || !pendingDetailFocusId) return;
		document.getElementById(`dataset-candidate-${pendingDetailFocusId}`)?.focus({
			preventScroll: true
		});
		pendingDetailFocusId = '';
	});

	$: pageStart = totalCount ? offset + 1 : 0;
	$: pageEnd = Math.min(offset + PAGE_SIZE, totalCount);
	$: hasPrevious = offset > 0;
	$: hasNext = offset + PAGE_SIZE < totalCount;
	function localInputTime(value: string | null) {
		if (!value || !Number.isFinite(Date.parse(value))) return '';
		const date = new Date(value);
		return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
	}

	function restoreFilters(url: URL) {
		const params = url.searchParams;
		const from = params.get('completed_from');
		const to = params.get('completed_to');
		const storedStatus = statuses.find((value) => value === params.get('status'));
		completedFrom = localInputTime(from);
		completedTo = localInputTime(to);
		taskFamily = params.getAll('task_families').join(', ');
		status = storedStatus ?? '';
		sort = params.get('sort') === 'newest' ? 'newest' : 'oldest';
		appliedSearch = url.search;
		appliedFilters = {
			completed_from: completedFrom && from ? new Date(from).toISOString() : undefined,
			completed_to: completedTo && to ? new Date(to).toISOString() : undefined,
			task_families: params.getAll('task_families'),
			status: storedStatus,
			sort
		};
		filterError = '';
		offset = 0;
		selectedIds = [];
		void loadCandidates();
	}

	async function loadCandidates() {
		if (!canReadDataset) return;
		const token = ++listRequestToken;
		loading = true;
		error = '';
		try {
			const result = await listSftCandidates({ ...appliedFilters, offset, limit: PAGE_SIZE });
			if (token !== listRequestToken) return;
			candidates = result.items;
			const visibleIds = new Set(candidates.map((candidate) => candidate.candidate_id));
			selectedIds = selectedIds.filter((id) => visibleIds.has(id));
			summary = result.summary;
			totalCount = result.total_count;
			offset = result.offset;
		} catch (err) {
			if (token === listRequestToken) {
				candidates = [];
				selectedIds = [];
				summary = null;
				totalCount = 0;
				error = errorMessage(err);
			}
		} finally {
			if (token === listRequestToken) loading = false;
		}
	}

	async function openCandidate(candidateId: string, fromList = false) {
		if (!candidateId.trim()) return;
		const token = ++detailRequestToken;
		if (fromList) detailTriggerId = candidateId;
		selectedCandidateId = candidateId;
		selectedCandidate = null;
		detailLoading = true;
		detailError = '';
		await tick();
		if (token !== detailRequestToken) return;
		if (detailDialog && !detailDialog.open) {
			detailDialog.showModal();
			detailCloseButton?.focus();
		}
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
		const triggerId = detailTriggerId;
		detailTriggerId = '';
		selectedCandidateId = null;
		selectedCandidate = null;
		detailLoading = false;
		detailError = '';
		if (detailDialog?.open) detailDialog.close();
		pendingDetailFocusId = triggerId;
	}

	function handleDrawerClose() {
		if (selectedCandidateId) closeCandidate();
	}

	function handleDrawerBackdropClick(event: MouseEvent) {
		if (event.target === detailDialog) closeCandidate();
	}

	function retryCandidate() {
		if (selectedCandidateId) void openCandidate(selectedCandidateId);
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
		const from = completedFrom ? new Date(completedFrom) : undefined;
		const to = completedTo ? new Date(completedTo) : undefined;
		if (from && to && from >= to) {
			filterError = $t('workspace.dataset.invalidRange');
			return;
		}
		const url = new SvelteURL($page.url);
		url.search = '';
		if (from) url.searchParams.set('completed_from', from.toISOString());
		if (to) url.searchParams.set('completed_to', to.toISOString());
		for (const family of taskFamily
			.split(',')
			.map((value) => value.trim())
			.filter(Boolean)) {
			url.searchParams.append('task_families', family);
		}
		if (status) url.searchParams.set('status', status);
		if (sort === 'newest') url.searchParams.set('sort', sort);
		if (url.search === $page.url.search) restoreFilters(url);
		else void navigateToFilters(url.search);
	}

	function clearFilters() {
		completedFrom = '';
		completedTo = '';
		taskFamily = '';
		status = '';
		applyFilters();
	}

	function toggleSort() {
		const url = new SvelteURL($page.url);
		if (sort === 'newest') url.searchParams.delete('sort');
		else url.searchParams.set('sort', 'newest');
		void navigateToFilters(url.search);
	}

	function navigateToFilters(search: string) {
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- The query is appended to the resolved Dataset route.
		return goto(`${resolve('/dataset')}${search}`, { keepFocus: true, noScroll: true });
	}

	function previousPage() {
		if (!hasPrevious || loading) return;
		selectedIds = [];
		offset = Math.max(0, offset - PAGE_SIZE);
		void loadCandidates();
	}

	function nextPage() {
		if (!hasNext || loading) return;
		selectedIds = [];
		offset += PAGE_SIZE;
		void loadCandidates();
	}

	function formatDate(value: string) {
		return new Date(value).toLocaleString();
	}

	function datasetLabel(group: string, value: unknown) {
		if (typeof value !== 'string' || !value) return $t('workspace.dataset.pending');
		const key = `workspace.dataset.${group}.${value}`;
		const label = $t(key);
		return label === key ? value : label;
	}

	function closeExportPanel() {
		exportPanelOpen = false;
	}
</script>

<svelte:head><title>{$t('workspace.dataset.title')}</title></svelte:head>

{#if !permissionsReady}
	<section class="dataset-access-state" aria-live="polite">
		<h2>{$t('workspace.dataset.permissionLoading')}</h2>
	</section>
{:else if !canReadDataset}
	<section class="dataset-access-state" aria-live="polite">
		<h2>{$t('workspace.dataset.permissionDenied')}</h2>
		<p>{$t('workspace.dataset.permissionDeniedDescription')}</p>
	</section>
{:else}
	<section aria-describedby="dataset-scope" class="dataset-page" aria-labelledby="dataset-title">
		<header class="page-heading">
			<div class="heading-copy">
				<h2 id="dataset-title">{$t('workspace.dataset.title')}</h2>
				<p id="dataset-scope">{$t('workspace.dataset.description')}</p>
			</div>
			{#if canExportDataset}
				<button
					class="btn btn--primary"
					type="button"
					aria-haspopup="dialog"
					aria-controls="dataset-export-dialog"
					on:click={() => (exportPanelOpen = true)}
				>
					{selectedIds.length
						? $t('workspace.dataset.exportSelected', { count: selectedIds.length })
						: $t('workspace.dataset.export')}
				</button>
			{/if}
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
		<div class="status-guide" aria-label={$t('workspace.dataset.statusGuideLabel')}>
			<strong>{$t('workspace.dataset.statusGuideTitle')}</strong>
			<span>{$t('workspace.dataset.statusGuidePath')}</span>
			<p>{$t('workspace.dataset.statusGuideDescription')}</p>
		</div>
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
					<option value="ready">{datasetLabel('candidateStatuses', 'ready')}</option>
					<option value="excluded">{datasetLabel('candidateStatuses', 'excluded')}</option>
					<option value="failed">{datasetLabel('candidateStatuses', 'failed')}</option>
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
			<p class="filter-note">{$t('workspace.dataset.timeZone')}</p>
			{#if filterError}<p class="filter-error" role="alert">{filterError}</p>{/if}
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
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			<div
				class="table-shell"
				role="region"
				tabindex="0"
				aria-label={$t('workspace.dataset.tableLabel')}
			>
				<table>
					<thead>
						<tr>
							{#if canExportDataset}
								<th scope="col">
									<input
										type="checkbox"
										aria-label={$t('workspace.dataset.selectPage')}
										checked={selectedIds.length === candidates.length}
										indeterminate={selectedIds.length > 0 && selectedIds.length < candidates.length}
										on:change={(event) =>
											(selectedIds = event.currentTarget.checked
												? candidates.map((candidate) => candidate.candidate_id)
												: [])}
									/>
								</th>
							{/if}
							<th scope="col" aria-sort={sort === 'newest' ? 'descending' : 'ascending'}>
								<button type="button" class="table-sort" on:click={toggleSort}>
									{$t('workspace.dataset.completedAt')}
									{#if sort === 'newest'}<ArrowDown size={14} aria-hidden="true" />{:else}<ArrowUp
											size={14}
											aria-hidden="true"
										/>{/if}
								</button>
							</th>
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
							>
								{#if canExportDataset}
									<td
										><input
											type="checkbox"
											bind:group={selectedIds}
											value={candidate.candidate_id}
											aria-label={$t('workspace.dataset.selectCandidate', {
												id: candidate.candidate_id
											})}
										/></td
									>
								{/if}
								<td
									><time datetime={candidate.completed_at}
										>{formatDate(candidate.completed_at)}</time
									></td
								>
								<td>
									<button
										id={`dataset-candidate-${candidate.candidate_id}`}
										type="button"
										class="candidate-trigger"
										aria-haspopup="dialog"
										aria-controls="candidate-drawer"
										aria-label={`${candidate.candidate_id} · ${$t('workspace.dataset.openDetails')}`}
										on:click={() => void openCandidate(candidate.candidate_id, true)}
									>
										{candidate.task_family || $t('workspace.dataset.unknownTaskFamily')}
									</button>
								</td>
								<td
									>{candidate.feedback.length
										? `${candidate.feedback.length} ${$t('workspace.dataset.feedbackItems')}`
										: $t('workspace.dataset.noFeedback')}</td
								>
								<td>{datasetLabel('satisfaction', candidate.annotation?.satisfaction)}</td>
								<td>{datasetLabel('decisions', candidate.decision?.status)}</td>
								<td>{datasetLabel('exportSplits', candidate.split)}</td>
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

{#if canExportDataset || ($permissionState.status === 'loading' && $permissionState.userId)}
	<DatasetExportPanel
		open={exportPanelOpen}
		initialFrom={localInputTime(appliedFilters.completed_from ?? null)}
		initialTo={localInputTime(appliedFilters.completed_to ?? null)}
		initialFamily={appliedFilters.task_families?.join(', ') ?? ''}
		initialStatus={appliedFilters.status}
		initialIds={selectedIds}
		onClose={closeExportPanel}
		onCompleted={() => void loadCandidates()}
	/>
{/if}

<dialog
	id="candidate-drawer"
	class="candidate-drawer"
	aria-modal="true"
	aria-labelledby="candidate-drawer-title"
	aria-busy={detailLoading}
	bind:this={detailDialog}
	on:cancel|preventDefault={closeCandidate}
	on:close={handleDrawerClose}
	on:click={handleDrawerBackdropClick}
>
	<div class="candidate-drawer-panel">
		<header class="drawer-header">
			<div>
				<h2 id="candidate-drawer-title">
					{detailRow?.task_family || $t('workspace.dataset.detailsEyebrow')}
				</h2>
				<p class="drawer-meta">{selectedCandidateId}</p>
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
		{#if candidates.length > 1}
			<nav class="drawer-navigation" aria-label={$t('workspace.dataset.detailsEyebrow')}>
				<button
					class="btn btn--ghost btn--small"
					type="button"
					disabled={detailIndex <= 0}
					on:click={() => void openCandidate(candidates[detailIndex - 1].candidate_id)}
					>{$t('workspace.dataset.previous')}</button
				>
				<span>{detailIndex + 1} / {candidates.length}</span>
				<button
					class="btn btn--ghost btn--small"
					type="button"
					disabled={detailIndex >= candidates.length - 1}
					on:click={() => void openCandidate(candidates[detailIndex + 1].candidate_id)}
					>{$t('workspace.dataset.next')}</button
				>
			</nav>
		{/if}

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
						<span>{datasetLabel('processingStatuses', selectedCandidate.processing_state)}</span>
					</div>
					{#if selectedCandidate.messages.length}
						<div class="detail-messages">
							{#each selectedCandidate.messages as message (message.message_id)}
								<article
									class:detail-message--assistant={message.role === 'assistant'}
									class="detail-message"
								>
									<div class="detail-message-meta">
										<strong>{datasetLabel('messageRoles', message.role)}</strong>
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
										<span class:operation-failed={operation.status === 'failed'}
											>{datasetLabel('operationStatuses', operation.status)}</span
										>
									</summary>
									{#if operation.summary}<p>{operation.summary}</p>{/if}
									{#if operation.safe_output}<p class="operation-output">
											{operation.safe_output}
										</p>{/if}
									{#if operation.artifacts.length}
										<ul class="operation-artifacts">
											{#each operation.artifacts as artifact (String(artifact.artifact_id))}
												<li>
													{#if typeof artifact.href === 'string'}
														<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- Backend validates this internal artifact URL. -->
														<a href={artifactHref(artifact.href)}>
															{artifactText(artifact, 'title') ||
																artifactText(artifact, 'kind') ||
																$t('workspace.dataset.artifact')}
														</a>
													{:else}
														<span
															>{artifactText(artifact, 'title') ||
																artifactText(artifact, 'kind') ||
																$t('workspace.dataset.artifact')}</span
														>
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
											{citationText(citation, 'document_title') ||
												citationText(citation, 'source_ref') ||
												`${$t('workspace.dataset.citation')} ${index + 1}`}
										</a>
									{:else}
										<span
											>{citationText(citation, 'source_ref') ||
												`${$t('workspace.dataset.citation')} ${index + 1}`}</span
										>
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
	</div>
</dialog>

<style>
	.dataset-access-state {
		max-width: 620px;
		margin: 12vh auto;
		padding: 48px;
		border: 1px solid var(--border-default);
		border-radius: 20px;
		background: var(--surface-card);
		text-align: center;
	}
	.dataset-access-state h2 {
		margin: 8px 0;
	}
	.dataset-access-state p:last-child {
		margin: 0;
		color: var(--text-secondary);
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
		border-radius: var(--radius-md);
		background: var(--surface-card);
	}
	.dataset-summary span {
		color: var(--text-secondary);
		font-size: 12px;
	}
	.dataset-summary strong {
		font-size: 22px;
		letter-spacing: -0.03em;
	}
	.status-guide {
		display: grid;
		grid-template-columns: auto minmax(0, 1fr);
		align-items: baseline;
		column-gap: 10px;
		row-gap: 2px;
		padding: 12px 14px;
		border: 1px solid var(--info-border);
		border-radius: var(--radius-md);
		background: var(--info-bg);
		color: var(--text-primary);
		font-size: 13px;
	}
	.status-guide strong {
		font-size: 12px;
		color: var(--info-text);
	}
	.status-guide span {
		font-weight: 600;
	}
	.status-guide p {
		grid-column: 1 / -1;
		color: var(--text-secondary);
		font-size: 12px;
	}
	.filters {
		display: flex;
		flex-wrap: wrap;
		align-items: end;
		gap: 12px;
		padding: 16px;
		border: 1px solid var(--border-default);
		border-radius: var(--radius-md);
		background: var(--surface-card);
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
		border-radius: var(--radius-sm);
		background: var(--bg-subtle);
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
		background: var(--surface-card);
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
	.candidate-row:hover,
	.candidate-row:focus-within,
	.candidate-row.selected {
		background: var(--brand-soft);
	}
	.candidate-trigger,
	.table-sort {
		display: inline-flex;
		align-items: center;
		gap: var(--space-1);
		cursor: pointer;
		font-weight: 600;
		text-align: start;
	}
	.candidate-trigger {
		color: var(--brand-primary);
		text-decoration: underline;
		text-underline-offset: 0.18em;
	}
	.filter-note,
	.filter-error {
		width: 100%;
		color: var(--text-secondary);
		font-size: 0.85rem;
	}
	.filter-error {
		color: var(--danger-text);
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
	.candidate-drawer {
		position: fixed;
		inset: 0;
		width: 100vw;
		height: 100dvh;
		max-width: none;
		max-height: none;
		margin: 0;
		padding: 0;
		border: 0;
		background: transparent;
		color: inherit;
		justify-content: flex-end;
	}
	.candidate-drawer[open] {
		display: flex;
	}
	.candidate-drawer::backdrop {
		background: rgb(15 23 32 / 34%);
	}
	.candidate-drawer-panel {
		display: flex;
		width: min(480px, 100vw);
		height: 100%;
		flex-direction: column;
		border-left: 1px solid var(--border-default);
		background: linear-gradient(var(--surface-card), var(--surface-card)), var(--bg-page);
		color: var(--text-primary);
	}
	.drawer-header {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 16px;
		padding: 22px 24px;
		border-bottom: 1px solid var(--border-default);
		background: var(--surface-card);
	}
	.drawer-header h2 {
		margin-top: 6px;
		font-size: 18px;
		word-break: break-word;
	}
	.drawer-meta {
		margin-top: 4px;
		color: var(--text-secondary);
		font-size: 12px;
		word-break: break-word;
	}
	.drawer-navigation {
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: var(--space-2) var(--space-6);
		border-bottom: 1px solid var(--border-default);
		color: var(--text-secondary);
		font-size: 0.85rem;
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
		color: var(--danger-text);
	}
	.drawer-state small {
		color: var(--text-secondary);
		word-break: break-word;
	}
	.drawer-spinner {
		width: 18px;
		height: 18px;
		border: 2px solid var(--border-default);
		border-top-color: var(--brand-primary);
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
		background: var(--surface-card);
	}
	.detail-message--assistant {
		border-color: color-mix(in srgb, var(--brand-primary) 28%, var(--border-default));
		background: color-mix(in srgb, var(--brand-soft) 45%, var(--surface-card));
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
		background: var(--surface-card);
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
		color: var(--success-text);
		font-size: 11px;
		text-transform: uppercase;
	}
	.detail-operation summary > span.operation-failed {
		color: var(--danger-text);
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
		color: var(--brand-primary);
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
		.dataset-summary {
			grid-template-columns: repeat(2, minmax(0, 1fr));
		}
		.filters label {
			flex: 1 1 170px;
			min-width: 0;
		}
		.filters input,
		.filters select {
			width: 100%;
			min-width: 0;
			font-size: 1rem;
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
		.candidate-drawer-panel {
			width: 100vw;
		}
	}
	@media (max-width: 380px) {
		.dataset-summary {
			grid-template-columns: 1fr;
		}
	}
</style>
