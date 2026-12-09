<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/stores';
	import { onDestroy, onMount } from 'svelte';
	import { Plus, Upload, Search, Library, ArrowRight, Ellipsis } from '@lucide/svelte';
	import { errorMessage } from './_shared/api';
	import { authState } from './_shared/authState';

	import {
		createWorkspace,
		workspaces,
		deleteWorkspace,
		fetchWorkspaces,
		getWorkspaceStatusGroup,
		type Workspace
	} from '$lib/workspace/workspaces';
	import { language, t } from './_shared/i18n';
	import { permissionState } from './_shared/permissions';
	import { prepareWorkspaceDocument } from './_shared/researchWorkItems';

	const statusFilters = ['all', 'complete', 'ready', 'processing', 'attention'] as const;
	type StatusFilter = (typeof statusFilters)[number];

	const futureCards = [
		{
			key: 'dataset',
			icon: 'DS'
		},
		{
			key: 'researchFactDb',
			icon: 'DB'
		},
		{
			key: 'benchmark',
			icon: 'BM'
		},
		{
			key: 'experimentPlan',
			icon: 'EX'
		},
		{
			key: 'closedLoop',
			icon: 'AI'
		}
	];

	let loading = false;
	let error = '';
	let isCreateOpen = false;
	let createDialog: HTMLDialogElement;
	let name = '';
	let description = '';
	let createLoading = false;
	let createError = '';
	let notice = '';
	let deletingWorkspaceId = '';
	let rowMessages: Record<string, { message: string; type: 'info' | 'error' }> = {};
	let searchTerm = '';
	let statusFilter: StatusFilter = 'all';
	let openRowMenuId = '';
	let rowMenuPanelStyle = '';
	let workspacePollTimer: ReturnType<typeof setTimeout> | null = null;

	$: locale = $language === 'zh' ? 'zh-CN' : 'en-US';
	$: sortedWorkspaces = [...$workspaces].sort(compareWorkspacesByUpdated);
	$: latestWorkspaceId = sortedWorkspaces[0]?.workspace_id ?? '';
	$: canReadDataset =
		$permissionState.status === 'ready' &&
		$permissionState.codes.includes('training_data.read');
	$: visibleWorkspaces = sortedWorkspaces.filter((workspace) => {
		const query = searchTerm.trim().toLowerCase();
		const matchesQuery =
			!query ||
			workspace.name?.toLowerCase().includes(query) ||
			workspace.description?.toLowerCase().includes(query);

		return matchesQuery && matchesStatusFilter(workspace, statusFilter);
	});
	$: if (
		$page.url?.pathname === '/' &&
		$page.url.searchParams.get('create') === 'workspace' &&
		!isCreateOpen
	) {
		openCreate();
	}

	let hasLoadedWorkspaces = false;

	$: if ($authState.status === 'authenticated' && !hasLoadedWorkspaces) {
		hasLoadedWorkspaces = true;
		void loadWorkspaces();
	}

	$: if ($authState.status === 'anonymous') {
		clearWorkspacePoll();
		loading = false;
	}

	onMount(() => {
		if ($authState.status === 'authenticated' && !hasLoadedWorkspaces) {
			hasLoadedWorkspaces = true;
			void loadWorkspaces();
		}
	});

	onDestroy(() => {
		clearWorkspacePoll();
	});

	function clearWorkspacePoll() {
		if (workspacePollTimer) {
			clearTimeout(workspacePollTimer);
			workspacePollTimer = null;
		}
	}

	function hasProcessingWorkspaces(items: Workspace[]) {
		return items.some((workspace) => getWorkspaceStatusGroup(workspace) === 'processing');
	}

	function scheduleWorkspacePoll() {
		clearWorkspacePoll();
		workspacePollTimer = setTimeout(() => {
			void loadWorkspaces(false);
		}, 2500);
	}

	async function loadWorkspaces(showLoading = true) {
		error = '';
		if (showLoading) loading = true;
		try {
			const items = await fetchWorkspaces();
			if (hasProcessingWorkspaces(items)) {
				scheduleWorkspacePoll();
			} else {
				clearWorkspacePoll();
			}
		} catch (err) {
			error = errorMessage(err);
		} finally {
			if (showLoading) loading = false;
		}
	}

	function compareWorkspacesByUpdated(left: Workspace, right: Workspace) {
		const leftTime = left.updated_at ?? left.created_at ?? '';
		const rightTime = right.updated_at ?? right.created_at ?? '';
		return rightTime.localeCompare(leftTime);
	}

	function setNotice(message: string) {
		notice = message;
		window.setTimeout(() => {
			if (notice === message) {
				notice = '';
			}
		}, 3000);
	}

	function openCreate() {
		isCreateOpen = true;
		createError = '';
		openRowMenuId = '';
	}

	function showCreateDialog(node: HTMLDialogElement) {
		node.showModal();
	}

	function closeCreate() {
		createDialog?.close();
		isCreateOpen = false;
		name = '';
		description = '';
		createError = '';

		if ($page.url?.searchParams.get('create') === 'workspace') {
			void goto(resolve('/'), { replaceState: true, noScroll: true });
		}
	}

	async function submitCreate(event: SubmitEvent) {
		event.preventDefault();
		createError = '';

		if (!name.trim()) {
			createError = $t('create.errorName');
			return;
		}

		createLoading = true;
		try {
			const result = await createWorkspace({
				name: name.trim(),
				description: description.trim()
			});
			closeCreate();
			await loadWorkspaces();
			await goto(resolve('/workspaces/[id]', { id: result.workspace_id }));
		} catch (err) {
			createError = errorMessage(err);
		} finally {
			createLoading = false;
		}
	}

	function formatDate(value?: string) {
		if (!value) return $t('home.updatedPlaceholder');
		const date = new Date(value);
		if (Number.isNaN(date.getTime())) return value;
		return new Intl.DateTimeFormat(locale, {
			year: 'numeric',
			month: '2-digit',
			day: '2-digit',
			hour: '2-digit',
			minute: '2-digit',
			hour12: false
		})
			.format(date)
			.replace(',', '');
	}

	function formatCount(value: unknown) {
		if (typeof value === 'number' && Number.isFinite(value)) return String(value);
		if (typeof value === 'string' && value.trim() !== '') return value;
		return $t('home.metricsPlaceholder');
	}

	function matchesStatusFilter(workspace: Workspace, filter: StatusFilter) {
		if (filter === 'all') return true;
		return getWorkspaceStatusGroup(workspace) === filter;
	}

	function statusLabel(workspace: Workspace) {
		const group = getWorkspaceStatusGroup(workspace);
		if (group === 'complete') return $t('home.statusDisplay.complete');
		if (group === 'ready') return $t('home.statusDisplay.ready');
		if (group === 'processing') return $t('home.statusDisplay.processing');
		if (group === 'attention') return $t('home.statusDisplay.attention');
		return $t('home.statusDisplay.pending');
	}

	function buildActionLabel(workspace: Workspace) {
		const group = getWorkspaceStatusGroup(workspace);
		if (group === 'processing') return $t('home.actionProcessing');
		if (group === 'ready') return $t('home.actionReady');
		if (group === 'complete' || group === 'attention') return $t('home.actionRetryProcessing');
		return $t('home.actionStartProcessing');
	}

	function isBuildActionDisabled(workspace: Workspace) {
		const group = getWorkspaceStatusGroup(workspace);
		return group === 'processing' || group === 'ready' || !workspace.paper_count;
	}

	function buildActionTitle(workspace: Workspace) {
		if (!workspace.paper_count) return $t('home.indexNoFiles');
		const group = getWorkspaceStatusGroup(workspace);
		if (group === 'processing') return $t('home.actionProcessing');
		if (group === 'ready') return $t('home.actionReadyTitle');
		return buildActionLabel(workspace);
	}

	function nextStep(workspace: Workspace) {
		const group = getWorkspaceStatusGroup(workspace);
		if (group === 'processing') {
			return $t('home.nextProgress');
		}

		if (group === 'ready') {
			return $t('home.nextWorkspace');
		}

		if (group === 'complete') {
			return $t('home.nextCompare');
		}

		return $t('home.nextWorkspace');
	}

	function toggleRowMenu(workspaceId: string, event: MouseEvent) {
		if (openRowMenuId === workspaceId) {
			openRowMenuId = '';
			rowMenuPanelStyle = '';
			return;
		}

		const button = event.currentTarget;
		if (button instanceof HTMLElement) {
			const rect = button.getBoundingClientRect();
			const margin = 12;
			const menuWidth = 164;
			const menuHeight = 132;
			const top = Math.max(
				margin,
				Math.min(rect.bottom + 8, window.innerHeight - menuHeight - margin)
			);
			const left = Math.max(
				margin,
				Math.min(rect.right - menuWidth, window.innerWidth - menuWidth - margin)
			);
			rowMenuPanelStyle = `--row-menu-top: ${Math.round(top)}px; --row-menu-left: ${Math.round(left)}px;`;
		}

		openRowMenuId = workspaceId;
	}

	function setRowMessage(id: string, message: string, type: 'info' | 'error' = 'info') {
		rowMessages = { ...rowMessages, [id]: { message, type } };
		window.setTimeout(() => {
			const remainingMessages = { ...rowMessages };
			delete remainingMessages[id];
			rowMessages = remainingMessages;
		}, 3000);
	}

	async function runBuild(workspace: Workspace) {
		openRowMenuId = '';
		const pendingDocuments = workspace.documents.filter((document) => document.status !== 'ready');
		if (!workspace.documents.length) {
			setRowMessage(workspace.workspace_id, $t('home.indexNoFiles'), 'error');
			return;
		}
		if (!pendingDocuments.length) {
			setRowMessage(workspace.workspace_id, $t('home.indexStarted'));
			return;
		}

		try {
			setRowMessage(workspace.workspace_id, $t('home.indexing'));
			const runs = await Promise.all(
				pendingDocuments.map((document) =>
					prepareWorkspaceDocument(workspace.workspace_id, document.document_id)
				)
			);
			workspaces.update((items) =>
				items.map((item) =>
					item.workspace_id === workspace.workspace_id
						? {
								...item,
								status: 'running',
								updated_at: new Date().toISOString()
							}
						: item
				)
			);
			scheduleWorkspacePoll();
			setRowMessage(workspace.workspace_id, $t('home.indexStarted'));
		} catch (err) {
			setRowMessage(workspace.workspace_id, errorMessage(err), 'error');
		}
	}

	async function removeWorkspace(workspace: Workspace) {
		openRowMenuId = '';
		if (deletingWorkspaceId) return;

		const name = workspace.name?.trim() || $t('workspace.unknownName');
		if (!window.confirm($t('home.deleteConfirm', { name }))) {
			return;
		}

		deletingWorkspaceId = workspace.workspace_id;
		setRowMessage(workspace.workspace_id, $t('home.deleting'));

		try {
			await deleteWorkspace(workspace.workspace_id);
			setNotice($t('home.deleted', { name }));
		} catch (err) {
			setRowMessage(workspace.workspace_id, errorMessage(err), 'error');
		} finally {
			deletingWorkspaceId = '';
		}
	}
</script>

<svelte:head>
	<title>{$t('home.title')}</title>
</svelte:head>

<section class="home-hero">
	<h1>{$t('home.title')}</h1>
	<p class="home-lead">{$t('home.lead')}</p>
	<div class="home-actions" aria-label={$t('home.heroActionsLabel')}>
		<button class="home-button home-button--primary" type="button" on:click={openCreate}>
			<Plus size={16} aria-hidden="true" />
			{$t('home.primaryAction')}
		</button>
		{#if latestWorkspaceId}
			<a
				class="home-button home-button--secondary"
				href={resolve('/workspaces/[id]/documents', { id: latestWorkspaceId })}
			>
				<Upload size={16} aria-hidden="true" />
				{$t('home.secondaryAction')}
			</a>
		{:else}
			<button class="home-button home-button--secondary" type="button" on:click={openCreate}>
				<Upload size={16} aria-hidden="true" />
				{$t('home.secondaryAction')}
			</button>
		{/if}
	</div>
</section>

<section class="recent-card" aria-labelledby="recent-workspaces-title">
	<div class="recent-card__header">
		<div class="section-heading">
			<span class="section-icon" aria-hidden="true"><Library size={20} /></span>
			<div>
				<h2 id="recent-workspaces-title">{$t('home.recentTitle')}</h2>
				<p>{$t('home.recentSubtitle')}</p>
			</div>
		</div>
		<div class="recent-controls">
			<label class="sr-only" for="workspace-search">{$t('home.searchLabel')}</label>
			<div class="search-field">
				<Search size={16} aria-hidden="true" />
				<input
					id="workspace-search"
					bind:value={searchTerm}
					type="search"
					placeholder={$t('home.searchPlaceholder')}
				/>
			</div>
			<label class="sr-only" for="workspace-status-filter">{$t('home.filterLabel')}</label>
			<select id="workspace-status-filter" bind:value={statusFilter} class="filter-select">
				{#each statusFilters as filter (filter)}
					<option value={filter}>{$t(`home.filter.${filter}`)}</option>
				{/each}
			</select>
		</div>
	</div>

	{#if loading}
		<div class="home-status" role="status" aria-live="polite">{$t('home.loading')}</div>
	{/if}

	{#if error}
		<div class="home-status home-status--error" role="alert">{error}</div>
	{/if}

	{#if notice}
		<div class="home-status" role="status" aria-live="polite">{notice}</div>
	{/if}

	{#if !visibleWorkspaces.length && !loading}
		<div class="empty-panel">
			<h3>{$workspaces.length ? $t('home.noResultsTitle') : $t('home.emptyTitle')}</h3>
			<p>{$workspaces.length ? $t('home.noResultsDesc') : $t('home.emptyDesc')}</p>
			{#if !$workspaces.length}
				<button class="home-button home-button--primary" type="button" on:click={openCreate}>
					<Plus size={16} aria-hidden="true" />
					{$t('home.emptyCta')}
				</button>
			{/if}
		</div>
	{:else if visibleWorkspaces.length}
		<div class="workspaces-table-wrap">
			<table class="workspaces-table">
				<thead>
					<tr>
						<th>{$t('home.tableName')}</th>
						<th>{$t('home.tableStatus')}</th>
						<th>{$t('home.tableDocs')}</th>
						<th>{$t('home.tableUpdated')}</th>
						<th>{$t('home.tableNext')}</th>
						<th>{$t('home.tableActions')}</th>
					</tr>
				</thead>
				<tbody>
					{#each visibleWorkspaces as workspace (workspace.workspace_id)}
						{@const step = nextStep(workspace)}
						{@const statusGroup = getWorkspaceStatusGroup(workspace)}
						<tr>
							<td>
								<div class="workspace-main">
									<span>{workspace.name || $t('workspace.unknownName')}</span>
									{#if workspace.description}
										<small>{workspace.description}</small>
									{/if}
								</div>
							</td>
							<td>
								<span
									class="status-badge"
									class:complete={statusGroup === 'complete' || statusGroup === 'ready'}
									class:processing={statusGroup === 'processing'}
									class:attention={statusGroup === 'attention'}
									class:neutral={statusGroup === 'neutral'}
								>
									{statusLabel(workspace)}
								</span>
							</td>
							<td>{formatCount(workspace.paper_count)}</td>
							<td>{formatDate(workspace.updated_at || workspace.created_at)}</td>
							<td>
								<a
									class="next-link"
									href={resolve(
										statusGroup === 'complete'
											? '/workspaces/[id]/objectives'
											: '/workspaces/[id]',
										{ id: workspace.workspace_id }
									)}
								>
									{step}
									<ArrowRight size={16} aria-hidden="true" />
								</a>
							</td>
							<td>
								<div class="row-actions">
									<a
										class="enter-link"
										href={resolve('/workspaces/[id]', { id: workspace.workspace_id })}
										>{$t('home.actionEnter')}</a
									>
									<div class="row-menu">
										<button
											class="icon-button"
											type="button"
											aria-label={$t('home.moreActions', {
												name: workspace.name || $t('workspace.unknownName')
											})}
											aria-expanded={openRowMenuId === workspace.workspace_id}
											on:click={(event) => toggleRowMenu(workspace.workspace_id, event)}
										>
											<Ellipsis size={16} aria-hidden="true" />
										</button>
										{#if openRowMenuId === workspace.workspace_id}
											<div class="row-menu__panel" style={rowMenuPanelStyle}>
												<button
													type="button"
													disabled={isBuildActionDisabled(workspace)}
													title={buildActionTitle(workspace)}
													on:click={() => runBuild(workspace)}
												>
													{buildActionLabel(workspace)}
												</button>
												<button
													type="button"
													class="danger-menu-item"
													disabled={deletingWorkspaceId === workspace.workspace_id}
													on:click={() => removeWorkspace(workspace)}
												>
													{deletingWorkspaceId === workspace.workspace_id
														? $t('home.deleting')
														: $t('home.actionDelete')}
												</button>
											</div>
										{/if}
									</div>
								</div>
								{#if rowMessages[workspace.workspace_id]}
									<div
										class={`row-message ${rowMessages[workspace.workspace_id].type === 'error' ? 'row-message--error' : ''}`}
										role="status"
										aria-live="polite"
									>
										{rowMessages[workspace.workspace_id].message}
									</div>
								{/if}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>

		<div class="workspace-list">
			{#each visibleWorkspaces as workspace (workspace.workspace_id)}
				{@const step = nextStep(workspace)}
				{@const statusGroup = getWorkspaceStatusGroup(workspace)}
				<article class="workspace-list-card">
					<div class="workspace-list-card__header">
						<div class="workspace-main">
							<span>{workspace.name || $t('workspace.unknownName')}</span>
							{#if workspace.description}
								<small>{workspace.description}</small>
							{/if}
						</div>
						<span
							class="status-badge"
							class:complete={statusGroup === 'complete' || statusGroup === 'ready'}
							class:processing={statusGroup === 'processing'}
							class:attention={statusGroup === 'attention'}
							class:neutral={statusGroup === 'neutral'}
						>
							{statusLabel(workspace)}
						</span>
					</div>
					<div class="workspace-list-card__meta">
						<span>{$t('home.tableDocs')}: {formatCount(workspace.paper_count)}</span>
						<span
							>{$t('home.tableUpdated')}: {formatDate(
								workspace.updated_at || workspace.created_at
							)}</span
						>
					</div>
					<div class="workspace-list-card__actions">
						<a
							class="next-link"
							href={resolve(
								statusGroup === 'complete' ? '/workspaces/[id]/objectives' : '/workspaces/[id]',
								{ id: workspace.workspace_id }
							)}
						>
							{step}
							<ArrowRight size={16} aria-hidden="true" />
						</a>
						<a
							class="enter-link"
							href={resolve('/workspaces/[id]', { id: workspace.workspace_id })}
							>{$t('home.actionEnter')}</a
						>
					</div>
					{#if rowMessages[workspace.workspace_id]}
						<div
							class={`row-message ${rowMessages[workspace.workspace_id].type === 'error' ? 'row-message--error' : ''}`}
							role="status"
							aria-live="polite"
						>
							{rowMessages[workspace.workspace_id].message}
						</div>
					{/if}
				</article>
			{/each}
		</div>
	{/if}
</section>

<details class="future-workspace">
	<summary class="section-heading section-heading--future">
		<div>
			<h2>{$t('home.futureTitle')}</h2>
			<p>{$t('home.futureSubtitle')}</p>
		</div>
	</summary>
	<div class="future-grid">
		{#each futureCards as card (card.key)}
			{#if card.key === 'dataset' && canReadDataset}
				<a class="future-card future-card--link" href={resolve('/dataset')}>
					<div class="future-card__icon" aria-hidden="true">{card.icon}</div>
					<h3>{$t(`home.future.${card.key}.title`)}</h3>
					<p>{$t(`home.future.${card.key}.desc`)}</p>
					<span>{$t('home.openExtension')}</span>
				</a>
			{:else if card.key !== 'dataset'}
				<article class="future-card">
					<div class="future-card__icon" aria-hidden="true">{card.icon}</div>
					<h3>{$t(`home.future.${card.key}.title`)}</h3>
					<p>{$t(`home.future.${card.key}.desc`)}</p>
					<span>{$t('home.comingSoon')}</span>
				</article>
			{/if}
		{/each}
	</div>
</details>

{#if isCreateOpen}
	<dialog
		class="modal create-dialog"
		aria-labelledby="create-workspace-title"
		bind:this={createDialog}
		use:showCreateDialog
		on:cancel|preventDefault={closeCreate}
		on:close={closeCreate}
		on:click|self={closeCreate}
	>
		<div class="modal-header">
			<h3 id="create-workspace-title">{$t('create.title')}</h3>
		</div>
		<form class="modal-form" on:submit={submitCreate}>
			<div class="field">
				<label for="workspace-name">{$t('create.nameLabel')}</label>
				<input
					id="workspace-name"
					class="input"
					bind:value={name}
					placeholder={$t('create.namePlaceholder')}
					required
				/>
			</div>
			<div class="field">
				<label for="workspace-desc">{$t('create.descLabel')}</label>
				<textarea
					id="workspace-desc"
					class="textarea"
					bind:value={description}
					placeholder={$t('create.descPlaceholder')}
					rows="3"
				></textarea>
				<span class="meta-text">{$t('create.descHelper')}</span>
			</div>
			{#if createError}
				<div class="status status--error" role="alert">{createError}</div>
			{/if}

			<div class="modal-actions">
				<button class="btn btn--ghost" type="button" on:click={closeCreate}>
					{$t('create.cancel')}
				</button>
				<button class="btn btn--primary" type="submit" disabled={createLoading}>
					{createLoading ? $t('create.creating') : $t('create.submit')}
				</button>
			</div>
		</form>
	</dialog>
{/if}

<style>
	.create-dialog {
		margin: auto;
		color: var(--text-primary);
	}
	.create-dialog::backdrop {
		background: rgba(10, 20, 40, 0.45);
	}
	.future-workspace > summary {
		cursor: pointer;
		padding: 12px 0;
		list-style: disclosure-closed;
		display: list-item;
	}
	.future-workspace > summary > div {
		display: inline-block;
		vertical-align: middle;
		margin-left: 8px;
	}
	.future-workspace[open] > summary {
		list-style-type: disclosure-open;
	}
	.future-workspace > summary h2 {
		font-size: 16px;
		line-height: 24px;
	}

	.home-hero {
		display: flex;
		flex-direction: column;
		gap: 16px;
		padding: 8px 0 0;
	}

	.home-hero h1 {
		margin: 0;
		color: var(--text-primary);
		font-size: 48px;
		font-weight: 700;
		line-height: 56px;
		letter-spacing: 0;
	}

	.home-lead {
		max-width: 680px;
		margin: 0;
		color: var(--text-secondary);
		font-size: 18px;
		line-height: 28px;
	}

	.home-actions {
		display: flex;
		flex-wrap: wrap;
		gap: 12px;
		margin-top: 8px;
	}

	.home-button,
	.enter-link,
	.icon-button {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		border: 1px solid transparent;
		cursor: pointer;
		font-weight: 600;
		transition:
			background 0.18s ease,
			border-color 0.18s ease,
			color 0.18s ease,
			transform 0.18s ease,
			box-shadow 0.18s ease;
	}

	.home-button {
		min-height: 44px;
		gap: 8px;
		padding: 0 18px;
		border-radius: var(--radius-md);
		font-size: 14px;
		line-height: 20px;
	}

	.home-button--primary {
		border-color: var(--brand-primary);
		background: var(--brand-primary);
		color: var(--on-brand);
		box-shadow: var(--shadow-xs);
	}

	.home-button--primary:hover {
		border-color: var(--brand-primary-hover);
		background: var(--brand-primary-hover);
	}

	.home-button--secondary {
		border-color: var(--border-strong);
		background: #fff;
		color: var(--text-primary);
	}

	.home-button--secondary:hover {
		border-color: #cbd5e1;
		background: #f8fafc;
	}

	.home-button:active,
	.enter-link:active,
	.icon-button:active {
		transform: scale(0.98);
	}

	.recent-card {
		display: flex;
		flex-direction: column;
		gap: 20px;
		padding: 24px;
		border: 1px solid var(--border-default);
		border-radius: var(--radius-lg);
		background: var(--surface-card);
	}

	.recent-card__header {
		display: flex;
		align-items: flex-end;
		justify-content: space-between;
		gap: 16px;
	}

	.section-heading {
		display: flex;
		align-items: flex-start;
		gap: 12px;
		min-width: 0;
	}

	.section-heading h2 {
		margin: 0;
		color: var(--text-primary);
		font-size: 24px;
		font-weight: 600;
		line-height: 32px;
	}

	.section-heading p {
		margin: 0;
		color: var(--text-secondary);
		font-size: 14px;
		line-height: 22px;
	}

	.section-icon {
		display: inline-flex;
		width: 40px;
		height: 40px;
		flex: 0 0 auto;
		align-items: center;
		justify-content: center;
		border: 1px solid var(--brand-border);
		border-radius: 999px;
		background: var(--brand-soft);
		color: var(--brand-primary);
		font-size: 12px;
		font-weight: 700;
		line-height: 1;
	}

	.recent-controls {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: 12px;
	}

	.search-field {
		display: flex;
		width: 280px;
		height: 40px;
		align-items: center;
		gap: 8px;
		padding: 0 14px;
		border: 1px solid var(--border-strong);
		border-radius: var(--radius-md);
		background: #fff;
		color: var(--text-tertiary);
		transition:
			border-color 0.18s ease,
			box-shadow 0.18s ease;
	}

	.search-field:focus-within {
		border-color: var(--brand-primary);
		box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
	}

	.search-field input {
		width: 100%;
		min-width: 0;
		border: 0;
		outline: 0;
		background: transparent;
		color: var(--text-primary);
		font-size: 14px;
		line-height: 22px;
	}

	.search-field input::placeholder {
		color: var(--text-tertiary);
	}

	.filter-select {
		width: 132px;
		height: 40px;
		padding: 0 12px;
		border: 1px solid var(--border-strong);
		border-radius: var(--radius-md);
		background: #fff;
		color: var(--text-primary);
		font-size: 14px;
		font-weight: 500;
		line-height: 22px;
	}

	.filter-select:focus {
		border-color: var(--brand-primary);
		box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
		outline: 0;
	}

	.home-status {
		border: 1px solid var(--info-border);
		border-radius: var(--radius-md);
		background: var(--info-bg);
		color: var(--info-text);
		padding: 10px 12px;
		font-size: 14px;
		line-height: 22px;
	}

	.home-status--error {
		border-color: var(--danger-border);
		background: var(--danger-bg);
		color: var(--danger-text);
	}

	.empty-panel {
		display: grid;
		justify-items: center;
		gap: 10px;
		padding: 36px 16px;
		text-align: center;
	}

	.empty-panel h3 {
		margin: 0;
		color: var(--text-primary);
		font-size: 18px;
		font-weight: 600;
		line-height: 26px;
	}

	.empty-panel p {
		max-width: 460px;
		margin: 0;
		color: var(--text-secondary);
		font-size: 14px;
		line-height: 22px;
	}

	.workspaces-table-wrap {
		overflow-x: auto;
	}

	.workspaces-table {
		width: 100%;
		min-width: 820px;
		border-collapse: collapse;
		color: var(--text-primary);
	}

	.workspaces-table th,
	.workspaces-table td {
		height: 56px;
		padding: 0 16px;
		border-bottom: 1px solid #eef2f7;
		text-align: left;
		vertical-align: middle;
		font-size: 14px;
		font-weight: 500;
		line-height: 22px;
		white-space: nowrap;
	}

	.workspaces-table th {
		height: 44px;
		color: var(--text-secondary);
		font-size: 12px;
		font-weight: 600;
		line-height: 18px;
	}

	.workspaces-table tbody tr {
		transition: background 0.18s ease;
	}

	.workspaces-table tbody tr:hover {
		background: #f8fafc;
	}

	.workspaces-table tbody tr:last-child td {
		border-bottom: 0;
	}

	.workspace-main {
		display: flex;
		min-width: 0;
		flex-direction: column;
		gap: 2px;
	}

	.workspace-main span {
		color: var(--text-primary);
		font-weight: 600;
	}

	.workspace-main small {
		max-width: 280px;
		overflow: hidden;
		color: var(--text-tertiary);
		font-size: 12px;
		font-weight: 400;
		line-height: 18px;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.status-badge {
		display: inline-flex;
		height: 24px;
		align-items: center;
		border: 1px solid var(--border-default);
		border-radius: 999px;
		padding: 0 8px;
		font-size: 12px;
		font-weight: 500;
		line-height: 18px;
	}

	.status-badge.complete {
		border-color: var(--success-border);
		background: var(--success-bg);
		color: var(--success-text);
	}

	.status-badge.processing {
		border-color: var(--warning-border);
		background: var(--warning-bg);
		color: var(--warning-text);
	}

	.status-badge.attention {
		border-color: var(--danger-border);
		background: var(--danger-bg);
		color: var(--danger-text);
	}

	.status-badge.neutral {
		border-color: #e2e8f0;
		background: #f1f5f9;
		color: var(--text-secondary);
	}

	.next-link {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		color: var(--brand-primary);
		font-size: 14px;
		font-weight: 600;
		line-height: 22px;
	}

	.next-link:hover {
		color: var(--brand-primary-hover);
	}

	.row-actions {
		position: relative;
		display: inline-flex;
		align-items: center;
		gap: 8px;
	}

	.enter-link {
		height: 36px;
		padding: 0 16px;
		border-color: var(--border-strong);
		border-radius: var(--radius-sm);
		background: #fff;
		color: var(--text-primary);
		font-size: 14px;
		line-height: 22px;
	}

	.enter-link:hover {
		border-color: #cbd5e1;
		background: #f8fafc;
	}

	.icon-button {
		width: 36px;
		height: 36px;
		border-color: transparent;
		border-radius: var(--radius-sm);
		background: transparent;
		color: var(--text-secondary);
		font-size: 15px;
		letter-spacing: 1px;
	}

	.icon-button:hover {
		border-color: var(--border-strong);
		background: #f8fafc;
		color: var(--text-primary);
	}

	.row-menu {
		position: relative;
	}

	.row-menu__panel {
		position: fixed;
		top: var(--row-menu-top, 0);
		left: var(--row-menu-left, 0);
		z-index: 30;
		display: grid;
		min-width: 148px;
		gap: 4px;
		padding: 6px;
		border: 1px solid var(--border-default);
		border-radius: var(--radius-md);
		background: #fff;
		box-shadow: var(--shadow-sm);
	}

	.row-menu__panel button {
		border: 0;
		border-radius: 10px;
		background: transparent;
		color: var(--text-primary);
		cursor: pointer;
		padding: 8px 10px;
		text-align: left;
		font-size: 13px;
		line-height: 20px;
	}

	.row-menu__panel button:hover {
		background: #f8fafc;
	}

	.row-menu__panel button:disabled {
		cursor: not-allowed;
		opacity: 0.5;
	}

	.row-menu__panel .danger-menu-item {
		color: var(--danger-text);
	}

	.row-message {
		margin-top: 8px;
		color: var(--info-text);
		font-size: 12px;
		line-height: 18px;
		white-space: normal;
	}

	.row-message--error {
		color: var(--danger-text);
	}

	.workspace-list {
		display: none;
	}

	.future-workspace {
		display: grid;
		gap: 16px;
		margin-top: -8px;
	}

	.future-grid {
		display: grid;
		grid-template-columns: repeat(4, minmax(0, 1fr));
		gap: 16px;
	}

	.future-card {
		display: flex;
		min-height: 170px;
		flex-direction: column;
		gap: 12px;
		padding: 20px;
		border: 1px solid var(--border-default);
		border-radius: var(--radius-lg);
		background: #fff;
		transition:
			border-color 0.18s ease,
			box-shadow 0.18s ease,
			transform 0.18s ease;
	}

	.future-card:hover {
		border-color: #d0dbea;
		box-shadow: var(--shadow-sm);
		transform: translateY(-2px);
	}

	.future-card--link {
		color: inherit;
		text-decoration: none;
	}

	.future-card__icon {
		display: inline-flex;
		width: 40px;
		height: 40px;
		align-items: center;
		justify-content: center;
		border: 1px solid var(--brand-border);
		border-radius: var(--radius-md);
		background: var(--brand-soft);
		color: var(--brand-primary);
		font-size: 12px;
		font-weight: 700;
	}

	.future-card h3 {
		margin: 0;
		color: var(--text-primary);
		font-size: 18px;
		font-weight: 600;
		line-height: 26px;
	}

	.future-card p {
		margin: 0;
		color: var(--text-secondary);
		font-size: 14px;
		line-height: 22px;
	}

	.future-card span {
		display: inline-flex;
		width: max-content;
		height: 24px;
		align-items: center;
		margin-top: auto;
		border-radius: 999px;
		background: #f1f5f9;
		color: var(--text-tertiary);
		padding: 0 8px;
		font-size: 12px;
		font-weight: 500;
		line-height: 18px;
	}

	.sr-only {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip: rect(0, 0, 0, 0);
		white-space: nowrap;
	}

	:global(:root[data-theme='dark']) .recent-card,
	:global(:root[data-theme='dark']) .future-card,
	:global(:root[data-theme='dark']) .workspace-list-card {
		border-color: var(--border-default);
		background: var(--surface-card);
	}

	:global(:root[data-theme='dark']) .home-button--secondary,
	:global(:root[data-theme='dark']) .search-field,
	:global(:root[data-theme='dark']) .filter-select,
	:global(:root[data-theme='dark']) .enter-link,
	:global(:root[data-theme='dark']) .row-menu__panel {
		border-color: var(--border-strong);
		background: rgba(12, 20, 34, 0.82);
		color: var(--text-primary);
	}

	:global(:root[data-theme='dark']) .workspaces-table tbody tr:hover,
	:global(:root[data-theme='dark']) .row-menu__panel button:hover,
	:global(:root[data-theme='dark']) .icon-button:hover {
		background: rgba(90, 150, 255, 0.14);
	}

	:global(:root[data-theme='dark']) .workspaces-table th,
	:global(:root[data-theme='dark']) .workspaces-table td {
		border-bottom-color: var(--border-default);
	}

	:global(:root[data-theme='dark']) .status-badge.neutral,
	:global(:root[data-theme='dark']) .future-card span {
		border-color: var(--border-default);
		background: rgba(120, 140, 180, 0.16);
		color: var(--text-tertiary);
	}

	@media (max-width: 1279px) {
		.home-hero h1 {
			font-size: 40px;
			line-height: 48px;
		}

		.future-grid {
			grid-template-columns: repeat(2, minmax(0, 1fr));
		}
	}

	@media (max-width: 900px) {
		.recent-card__header {
			align-items: flex-start;
			flex-direction: column;
		}

		.recent-controls {
			width: 100%;
			justify-content: flex-start;
		}

		.search-field {
			width: min(100%, 360px);
		}
	}

	@media (max-width: 767px) {
		.home-hero h1 {
			font-size: 32px;
			line-height: 40px;
		}

		.home-lead {
			font-size: 16px;
			line-height: 24px;
		}

		.home-actions,
		.recent-controls {
			align-items: stretch;
			flex-direction: column;
		}

		.home-button,
		.search-field,
		.filter-select {
			width: 100%;
		}

		.recent-card {
			padding: 20px;
		}

		.workspaces-table-wrap {
			display: none;
		}

		.workspace-list {
			display: grid;
			gap: 12px;
		}

		.workspace-list-card {
			display: grid;
			min-width: 0;
			gap: 12px;
			padding: 16px;
			border: 1px solid var(--border-default);
			border-radius: var(--radius-md);
			background: #fff;
		}

		.workspace-list-card__header,
		.workspace-list-card__actions {
			display: flex;
			align-items: flex-start;
			justify-content: space-between;
			flex-wrap: wrap;
			min-width: 0;
			gap: 12px;
		}

		.workspace-list-card .workspace-main {
			flex: 1 1 160px;
			max-width: 100%;
			overflow-wrap: anywhere;
		}

		.workspace-list-card__meta {
			display: grid;
			gap: 4px;
			color: var(--text-tertiary);
			font-size: 12px;
			line-height: 18px;
		}

		.future-grid {
			grid-template-columns: 1fr;
		}
	}
</style>
