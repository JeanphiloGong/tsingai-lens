<script lang="ts">
	import { onDestroy } from 'svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/stores';
	import { downloadBlob, errorMessage, getApiErrorReason } from '../../_shared/api';
	import { fetchDocumentProfiles } from '../../_shared/documents';
	import {
		listWorkspaceDocuments,
		uploadWorkspaceDocuments,
		type WorkspaceDocument
	} from '../../_shared/workspaceDocuments';
	import { t } from '../../_shared/i18n';
	import { fetchWorkspaceObjectives, type ObjectiveList } from '../../_shared/researchView';
	import {
		formWorkspaceResearchQuestions,
		getDocumentPreparation,
		getResearchWorkItem,
		isResearchWorkItemActive,
		prepareWorkspaceDocument,
		type DocumentPreparationState,
		type ResearchWorkItemDetail
	} from '../../_shared/researchWorkItems';

	let documents: WorkspaceDocument[] = [];
	let profiledIds: Set<string> | null = null;
	let profileCheckFailed = false;
	let profilePanelOpen = false;
	let documentRequest = 0;
	let workspaceGeneration = 0;
	let preparations: DocumentPreparationState[] = [];
	let discoveryWorkItem: ResearchWorkItemDetail | null = null;
	let objectiveList: ObjectiveList | null = null;
	let selectedFiles: File[] = [];
	let loading = false;
	let uploadLoading = false;
	let preparationLoading = false;
	let discoverySubmitting = false;
	let error = '';
	let notice = '';
	let loadedWorkspaceId = '';
	let fileInput: HTMLInputElement | null = null;
	let pollTimer: ReturnType<typeof setTimeout> | null = null;
	let workspaceId = '';
	let selectedArchiveDocumentIds: string[] = [];
	let archiveDownloading = false;
	let archiveError = '';
	let archiveNotice = '';
	let archivePanelOpen = false;
	const PREPARATION_REQUEST_CONCURRENCY = 3;

	type PreparationProgressSummary = {
		ready: number;
		total: number;
		active: number;
		percent: number;
		message: string;
	};

	$: activePreparations = preparations.filter((state) => state.status === 'processing');
	$: activeDiscoveryRun = isResearchWorkItemActive(discoveryWorkItem) ? discoveryWorkItem : null;
	$: discoveryLoading = discoverySubmitting || Boolean(activeDiscoveryRun);
	$: activeDocumentIds = new Set(activePreparations.map((state) => state.document_id));
	$: readyDocuments = documents.filter(
		(document) => document.status === 'ready' && !activeDocumentIds.has(document.document_id)
	);
	$: discoveryDocuments = readyDocuments.filter(
		(document) => document.preparation_fingerprint && profiledIds?.has(document.document_id)
	);
	$: missingProfiles = readyDocuments.filter(
		(document) =>
			profiledIds && (!document.preparation_fingerprint || !profiledIds.has(document.document_id))
	);
	$: processingDocuments = documents.filter(
		(document) => document.status === 'processing' || activeDocumentIds.has(document.document_id)
	);
	$: attentionDocuments = documents.filter(
		(document) =>
			['stored', 'uploaded', 'failed', 'partial_success'].includes(document.status) &&
			!activeDocumentIds.has(document.document_id)
	);
	$: objectiveCount = objectiveList?.objectives.length ?? 0;
	$: publishedCount =
		objectiveList?.objectives.filter((item) => item.published_analysis_version != null).length ?? 0;
	$: workspaceStage = objectiveCount
		? 'objectives'
		: discoveryLoading
			? 'forming'
			: processingDocuments.length
				? 'processing'
				: attentionDocuments.length
					? 'attention'
					: discoveryDocuments.length
						? 'ready'
						: readyDocuments.length
							? 'profiles'
							: 'empty';
	$: preparationProgress = buildPreparationProgress(documents, activePreparations);
	$: archiveSelectionCount = selectedArchiveDocumentIds.length;
	$: archiveSelectionTooMany = archiveSelectionCount > 100;

	const unsubscribePage = page.subscribe((currentPage) => {
		const nextWorkspaceId = currentPage.params.id ?? '';
		if (!nextWorkspaceId || nextWorkspaceId === loadedWorkspaceId) return;
		workspaceId = nextWorkspaceId;
		loadedWorkspaceId = nextWorkspaceId;
		workspaceGeneration += 1;
		documentRequest += 1;
		clearPoll();
		documents = [];
		profiledIds = null;
		profileCheckFailed = false;
		profilePanelOpen = false;
		preparationLoading = false;
		discoverySubmitting = false;
		notice = '';
		selectedFiles = [];
		uploadLoading = false;
		archiveNotice = '';
		archiveError = '';
		archiveDownloading = false;
		archivePanelOpen = false;
		preparations = [];
		discoveryWorkItem = null;
		objectiveList = null;
		selectedArchiveDocumentIds = [];
		void refreshAll();
	});

	onDestroy(() => {
		unsubscribePage();
		workspaceGeneration += 1;
		documentRequest += 1;
		clearPoll();
	});

	function clearPoll() {
		if (pollTimer) clearTimeout(pollTimer);
		pollTimer = null;
	}

	function schedulePoll() {
		clearPoll();
		if (!processingDocuments.length && !isResearchWorkItemActive(discoveryWorkItem)) return;
		pollTimer = setTimeout(() => void pollStatus(), 2500);
	}

	async function pollStatus() {
		const generation = workspaceGeneration;
		try {
			await loadDocuments();
			if (generation !== workspaceGeneration) return;
			await loadPreparations();
			if (generation !== workspaceGeneration) return;
			if (isResearchWorkItemActive(discoveryWorkItem) && discoveryWorkItem) {
				const detail = await getResearchWorkItem(discoveryWorkItem.work_item_id);
				if (generation !== workspaceGeneration) return;
				discoveryWorkItem = detail;
			}
			const finishedDiscovery = discoveryWorkItem;
			await loadObjectives();
			if (generation !== workspaceGeneration) return;
			if (finishedDiscovery?.current_stage === 'objectives_created') {
				notice = $t('overview.currentModel.discoveryComplete', {
					count: objectiveList?.objectives.length ?? 0
				});
			} else if (finishedDiscovery?.status === 'failed') {
				error = $t('overview.currentModel.discoveryFailed');
			}
		} catch (err) {
			if (generation === workspaceGeneration) error = errorMessage(err);
		}
		if (generation === workspaceGeneration) schedulePoll();
	}

	async function refreshAll() {
		const generation = workspaceGeneration;
		clearPoll();
		loading = true;
		error = '';
		try {
			await Promise.all([loadDocuments(true), loadObjectives()]);
			if (generation !== workspaceGeneration) return;
			await loadPreparations();
			if (generation !== workspaceGeneration) return;
			if (discoveryWorkItem?.status === 'failed') {
				error = $t('overview.currentModel.discoveryFailed');
			}
		} catch (err) {
			if (generation === workspaceGeneration) error = errorMessage(err);
		} finally {
			if (generation === workspaceGeneration) {
				loading = false;
				schedulePoll();
			}
		}
	}

	async function loadDocuments(refreshProfiles = false) {
		const request = ++documentRequest;
		const requestedWorkspaceId = workspaceId;
		const items = (await listWorkspaceDocuments(requestedWorkspaceId)).items;
		if (request !== documentRequest) return;
		const previous = new Map(documents.map((d) => [d.document_id, d]));
		const ready = items.filter((d) => d.status === 'ready');
		const needsCheck =
			refreshProfiles ||
			!profiledIds ||
			ready.some((d) => {
				const old = previous.get(d.document_id);
				return old?.status !== 'ready' || old.preparation_fingerprint !== d.preparation_fingerprint;
			});
		documents = items;
		const availableIds = new Set(items.map((document) => document.document_id));
		selectedArchiveDocumentIds = selectedArchiveDocumentIds.filter((documentId) =>
			availableIds.has(documentId)
		);
		if (!needsCheck) return;
		profiledIds = null;
		profileCheckFailed = false;
		const ids: string[] = [];
		try {
			// A preparation fingerprint can refer to an older classifier. Check
			// actual profile membership in pages, never one request per paper.
			let total = ready.length;
			while (ids.length < total) {
				const result = await fetchDocumentProfiles(requestedWorkspaceId, {
					offset: ids.length,
					limit: 500
				});
				if (request !== documentRequest) return;
				total = result.total;
				if (
					!Number.isSafeInteger(total) ||
					total < 0 ||
					(!result.items.length && ids.length < total)
				)
					throw new Error('error.requestFailed');
				ids.push(...result.items.map((profile) => profile.document_id));
			}
		} catch (err) {
			if (request !== documentRequest) return;
			if (getApiErrorReason(err) !== 'document_profiles_not_ready' || ids.length) {
				profileCheckFailed = true;
				return;
			}
		}
		profiledIds = new Set(ids);
	}

	async function loadPreparations() {
		const request = documentRequest;
		const requestedWorkspaceId = workspaceId;
		// The document list already carries preparation status. Only active progress
		// and failure details require an additional per-document request.
		const targets = documents.filter((document) =>
			['processing', 'failed', 'partial_success'].includes(document.status)
		);
		const states: DocumentPreparationState[] = [];
		let next = 0;
		async function readProgress() {
			while (request === documentRequest && next < targets.length) {
				const document = targets[next++];
				states.push(await getDocumentPreparation(requestedWorkspaceId, document.document_id));
			}
		}
		await Promise.all(
			Array.from(
				{ length: Math.min(targets.length, PREPARATION_REQUEST_CONCURRENCY) },
				readProgress
			)
		);
		if (request === documentRequest) preparations = states;
	}

	async function loadObjectives() {
		const generation = workspaceGeneration;
		const result = await fetchWorkspaceObjectives(workspaceId);
		if (generation === workspaceGeneration) objectiveList = result;
	}

	function preparationFor(documentId: string) {
		return preparations.find((state) => state.document_id === documentId) ?? null;
	}

	async function prepareDocuments(targets: WorkspaceDocument[]) {
		if (!targets.length || preparationLoading) return;
		const generation = workspaceGeneration;
		const requestedWorkspaceId = workspaceId;
		preparationLoading = true;
		error = '';
		notice = '';
		try {
			const queued: DocumentPreparationState[] = [];
			const failures: unknown[] = [];
			let nextTarget = 0;
			const worker = async () => {
				while (generation === workspaceGeneration && nextTarget < targets.length) {
					const target = targets[nextTarget++];
					try {
						queued.push(await prepareWorkspaceDocument(requestedWorkspaceId, target.document_id));
					} catch (err) {
						failures.push(err);
					}
				}
			};
			await Promise.all(
				Array.from({ length: Math.min(PREPARATION_REQUEST_CONCURRENCY, targets.length) }, () =>
					worker()
				)
			);
			if (generation !== workspaceGeneration) return;
			if (!queued.length && failures.length) throw failures[0];
			const queuedIds = new Set(queued.map((state) => state.document_id));
			preparations = [
				...queued,
				...preparations.filter((state) => !queuedIds.has(state.document_id))
			];
			await loadDocuments();
			if (generation !== workspaceGeneration) return;
			if (failures.length) {
				error = errorMessage(failures[0]);
			}
			notice = $t('overview.currentModel.preparationQueued', { count: queued.length });
		} catch (err) {
			if (generation === workspaceGeneration) error = errorMessage(err);
		} finally {
			if (generation === workspaceGeneration) {
				preparationLoading = false;
				schedulePoll();
			}
		}
	}

	async function discoverObjectives() {
		if (!discoveryDocuments.length || discoveryLoading) return;
		const generation = workspaceGeneration;
		discoverySubmitting = true;
		error = '';
		notice = '';
		try {
			const documentIds = discoveryDocuments.map((document) => document.document_id);
			const scope = await formWorkspaceResearchQuestions(workspaceId, documentIds);
			if (generation !== workspaceGeneration) return;
			discoveryWorkItem = {
				...scope,
				timeline_id: null,
				objective_id: null,
				parent_work_item_id: null,
				input_revision_ids: [],
				output_revision_ids: [],
				task_ids: [],
				requires_user_confirmation: false,
				blocked_reason: null
			};
			notice = $t('overview.currentModel.discoveryQueued');
			schedulePoll();
		} catch (err) {
			if (generation !== workspaceGeneration) return;
			if (getApiErrorReason(err) === 'research_objectives_not_ready') {
				profiledIds = null;
				profileCheckFailed = true;
			} else error = errorMessage(err);
		} finally {
			if (generation === workspaceGeneration) discoverySubmitting = false;
		}
	}

	async function upload() {
		if (!selectedFiles.length || uploadLoading) return;
		const generation = workspaceGeneration;
		uploadLoading = true;
		error = '';
		notice = '';
		try {
			const result = await uploadWorkspaceDocuments(workspaceId, selectedFiles);
			if (generation !== workspaceGeneration) return;
			selectedFiles = result.failures.map((failure) => failure.file);
			if (fileInput) fileInput.value = '';
			await loadDocuments();
			if (generation !== workspaceGeneration) return;
			if (result.failures.length) {
				error = result.failures
					.map((failure) => `${failure.file.name}: ${failure.message}`)
					.join('\n');
				notice = result.count
					? $t('overview.currentModel.uploadPartial', {
							uploaded: result.count,
							failed: result.failures.length
						})
					: $t('overview.currentModel.uploadFailed');
			} else {
				notice = $t('overview.currentModel.uploadComplete', { count: result.count });
			}
		} catch (err) {
			if (generation === workspaceGeneration) error = errorMessage(err);
		} finally {
			if (generation === workspaceGeneration) uploadLoading = false;
		}
	}

	function toggleAllArchiveSelection() {
		if (archiveSelectionCount === documents.length) {
			selectedArchiveDocumentIds = [];
			return;
		}
		selectedArchiveDocumentIds = documents.map((document) => document.document_id);
	}

	async function downloadSourceArchive() {
		if (!selectedArchiveDocumentIds.length || archiveSelectionTooMany || archiveDownloading) return;
		const generation = workspaceGeneration;
		archivePanelOpen = true;
		archiveDownloading = true;
		archiveError = '';
		archiveNotice = '';
		try {
			await downloadBlob(
				`/workspaces/${encodeURIComponent(workspaceId)}/source-archives`,
				`workspace-${workspaceId}-sources.zip`,
				{
					method: 'POST',
					body: JSON.stringify({ document_ids: selectedArchiveDocumentIds })
				}
			);
			if (generation === workspaceGeneration)
				archiveNotice = $t('overview.currentModel.export.archiveDownloaded');
		} catch (err) {
			if (generation === workspaceGeneration) archiveError = errorMessage(err);
		} finally {
			if (generation === workspaceGeneration) archiveDownloading = false;
		}
	}

	function documentStatus(document: WorkspaceDocument) {
		const key = `overview.currentModel.status.${document.status}`;
		const translated = $t(key);
		return translated === key ? document.status : translated;
	}

	function buildPreparationProgress(
		items: WorkspaceDocument[],
		active: DocumentPreparationState[]
	): PreparationProgressSummary | null {
		if (!active.length) return null;

		const activeDocumentIds = new Set(active.map((state) => state.document_id));
		const ready = items.filter(
			(document) => document.status === 'ready' && !activeDocumentIds.has(document.document_id)
		).length;
		const total = Math.max(items.length, ready + active.length);
		const activeProgress = active.reduce((sum, state) => sum + state.progress_percent / 100, 0);
		const percent = Math.round(((ready + activeProgress) / total) * 100);
		const message = String(
			active.find((state) => state.progress_detail?.message)?.progress_detail?.message ?? ''
		);

		return {
			ready,
			total,
			active: active.length,
			percent,
			message
		};
	}
</script>

<svelte:head><title>{$t('overview.title')}</title></svelte:head>

<section class="overview-page fade-up">
	<header class="overview-heading">
		<div>
			<h2>{$t('overview.currentModel.title')}</h2>
			<p>{$t('overview.currentModel.lead')}</p>
		</div>
		<div class="header-actions">
			<input
				class="file-input"
				bind:this={fileInput}
				type="file"
				multiple
				accept="application/pdf,.pdf"
				aria-label={$t('overview.actions.uploadDocuments')}
				on:change={(event) =>
					(selectedFiles = Array.from((event.currentTarget as HTMLInputElement).files ?? []))}
			/>
			<button class="btn btn--ghost" type="button" on:click={() => fileInput?.click()}>
				{$t('overview.actions.uploadDocuments')}
			</button>
			<button class="btn btn--ghost" type="button" on:click={refreshAll} disabled={loading}>
				{$t('overview.actions.refreshStatus')}
			</button>
		</div>
	</header>

	{#if selectedFiles.length}
		<div class="upload-selection" role="status">
			<span>{$t('overview.currentModel.uploadReady', { count: selectedFiles.length })}</span>
			<button
				class="btn btn--primary btn--small"
				type="button"
				on:click={upload}
				disabled={uploadLoading}
			>
				{uploadLoading
					? $t('documents.uploading')
					: $t('overview.currentModel.uploadSelected', { count: selectedFiles.length })}
			</button>
		</div>
	{/if}

	{#if error}<p class="state state--error" role="alert">{error}</p>{/if}
	{#if profileCheckFailed}<p class="state state--error" role="alert">
			{$t('overview.currentModel.profileCheckFailed')}
		</p>{/if}
	{#if notice}<p class="state state--notice" role="status" aria-live="polite">{notice}</p>{/if}

	<section class={`research-state research-state--${workspaceStage}`} aria-live="polite">
		<div class="research-state__copy">
			{#if objectiveList !== null && (workspaceStage !== 'profiles' || profiledIds)}
				<h3>{$t(`overview.currentModel.state.${workspaceStage}.title`)}</h3>
				<p>
					{$t(`overview.currentModel.state.${workspaceStage}.body`, {
						papers: documents.length,
						ready: discoveryDocuments.length,
						processing: processingDocuments.length,
						objectives: objectiveCount
					})}
				</p>
			{/if}
			{#if preparationProgress}
				<div
					class="active-progress"
					role="status"
					aria-label={$t('overview.currentModel.preparationProgressTitle')}
				>
					<div class="active-progress__header">
						<span>{$t('overview.currentModel.preparationProgressTitle')}</span>
						<strong>{preparationProgress.percent}%</strong>
					</div>
					<div
						class="active-progress__track"
						role="progressbar"
						aria-label={$t('overview.currentModel.preparationProgressTitle')}
						aria-valuemin="0"
						aria-valuemax="100"
						aria-valuenow={preparationProgress.percent}
						aria-valuetext={`${preparationProgress.percent}%`}
					>
						<span style={`width: ${preparationProgress.percent}%`}></span>
					</div>
					<div class="active-progress__meta">
						<span>
							{$t('overview.currentModel.preparationProgressReady', {
								ready: preparationProgress.ready,
								total: preparationProgress.total
							})}
						</span>
						<span>
							{$t('overview.currentModel.preparationProgressActive', {
								count: preparationProgress.active
							})}
						</span>
					</div>
					{#if preparationProgress.message}<small>{preparationProgress.message}</small>{/if}
				</div>
			{/if}
			{#if activeDiscoveryRun}
				<div
					class="active-progress"
					role="status"
					aria-label={$t('overview.currentModel.discoveryProgressTitle')}
				>
					<div class="active-progress__header">
						<span>{$t('overview.currentModel.discoveryProgressTitle')}</span>
					</div>
					<progress aria-label={$t('overview.currentModel.discoveryProgressTitle')}></progress>
					<small>{$t('overview.currentModel.discovering')}</small>
				</div>
			{/if}
		</div>

		<div class="research-state__actions">
			{#if objectiveCount}
				<a
					class="btn btn--primary"
					href={resolve('/workspaces/[id]/objectives', { id: workspaceId })}
				>
					{$t('overview.currentModel.openObjectives')}
				</a>
			{:else if attentionDocuments.length}
				<button
					class="btn btn--primary"
					type="button"
					disabled={preparationLoading}
					on:click={() => prepareDocuments(attentionDocuments)}
				>
					{$t('overview.currentModel.preparePending', { count: attentionDocuments.length })}
				</button>
			{:else if discoveryDocuments.length && objectiveList !== null}
				<button
					class="btn btn--primary"
					type="button"
					disabled={discoveryLoading}
					on:click={discoverObjectives}
				>
					{discoveryLoading
						? $t('overview.currentModel.discovering')
						: $t('overview.currentModel.discover', { count: discoveryDocuments.length })}
				</button>
			{:else if readyDocuments.length}
				<a
					class="btn btn--primary"
					href={resolve('/workspaces/[id]/documents', { id: workspaceId })}
					>{$t('workspace.tabs.papers')}</a
				>
			{:else if !documents.length}
				<button class="btn btn--primary" type="button" on:click={() => fileInput?.click()}>
					{$t('overview.actions.uploadDocuments')}
				</button>
			{/if}

			{#if objectiveList !== null && !objectiveCount && discoveryDocuments.length && attentionDocuments.length}
				<button
					class="btn btn--ghost"
					type="button"
					on:click={discoverObjectives}
					disabled={discoveryLoading}
				>
					{discoveryLoading
						? $t('overview.currentModel.discovering')
						: $t('overview.currentModel.discover', { count: discoveryDocuments.length })}
				</button>
			{/if}
		</div>
	</section>

	<div class="research-progress" aria-label={$t('overview.currentModel.summaryLabel')}>
		<div class:complete={documents.length > 0}>
			<span>1</span>
			<div>
				<strong>{$t('overview.currentModel.progress.collected')}</strong><small
					>{documents.length}</small
				>
			</div>
		</div>
		<div class:complete={readyDocuments.length > 0} class:active={processingDocuments.length > 0}>
			<span>2</span>
			<div>
				<strong>{$t('overview.currentModel.progress.understood')}</strong><small
					>{readyDocuments.length}</small
				>
			</div>
		</div>
		<div class:complete={objectiveCount > 0} class:active={Boolean(activeDiscoveryRun)}>
			<span>3</span>
			<div>
				<strong>{$t('overview.currentModel.progress.objectives')}</strong><small
					>{objectiveList === null ? '--' : objectiveCount}</small
				>
			</div>
		</div>
		<div class:complete={publishedCount > 0} class:actionable={objectiveCount > 0}>
			<span>4</span>
			<div>
				{#if objectiveCount}
					<a href={resolve('/workspaces/[id]/objectives', { id: workspaceId })}>
						<strong>{$t('overview.currentModel.progress.analysis')}</strong>
					</a>
					<small>{$t('objectiveWorkspace.stage.publishedCount', { count: publishedCount })}</small>
				{:else}
					<strong>{$t('overview.currentModel.progress.analysis')}</strong><small>--</small>
				{/if}
			</div>
		</div>
	</div>

	{#if documents.length}
		<details class="export-panel" bind:open={archivePanelOpen} aria-label="导出集合资料">
			<summary class="export-panel__summary">
				<div>
					<h3>{$t('overview.currentModel.export.title')}</h3>
					<p>{$t('overview.currentModel.export.lead')}</p>
				</div>
			</summary>
			{#if archivePanelOpen}<div class="export-panel__body">
					<label class="export-select-all">
						<input
							type="checkbox"
							checked={archiveSelectionCount === documents.length}
							disabled={archiveDownloading}
							on:change={toggleAllArchiveSelection}
						/>
						<span>{$t('overview.currentModel.export.selectAll')}</span>
					</label>
					<div class="export-document-list">
						{#each documents as document (document.document_id)}
							<label class="export-document">
								<input
									type="checkbox"
									value={document.document_id}
									bind:group={selectedArchiveDocumentIds}
									disabled={archiveDownloading}
									aria-label={`${$t('overview.currentModel.export.selectDocument')} ${document.filename}`}
								/>
								<span>
									<strong>{document.filename}</strong>
									<small>{documentStatus(document)}</small>
								</span>
							</label>
						{/each}
					</div>
					<div class="export-panel__actions">
						<span class="export-selection" role="status">
							{$t('overview.currentModel.export.selected', { count: archiveSelectionCount })}
						</span>
						<button
							class="btn btn--ghost btn--small"
							type="button"
							disabled={!archiveSelectionCount || archiveSelectionTooMany || archiveDownloading}
							on:click={downloadSourceArchive}
						>
							{archiveDownloading
								? $t('overview.currentModel.export.downloading')
								: $t('overview.currentModel.export.downloadArchive')}
						</button>
					</div>
					{#if archiveSelectionTooMany}
						<p class="export-error" role="alert">
							{$t('overview.currentModel.export.selectionLimit')}
						</p>
					{:else if !archiveSelectionCount}
						<p class="export-help">{$t('overview.currentModel.export.selectionHelp')}</p>
					{/if}
					{#if archiveNotice}<p class="export-success" role="status">{archiveNotice}</p>{/if}
					{#if archiveError}<p class="export-error" role="alert">{archiveError}</p>{/if}
				</div>{/if}
		</details>
	{/if}

	{#if missingProfiles.length}
		<details class="attention-panel" bind:open={profilePanelOpen}>
			<summary>
				<span>
					<strong
						>{$t('overview.currentModel.profileRefreshTitle', {
							count: missingProfiles.length
						})}</strong
					>
					<small>{$t('overview.currentModel.profileRefreshLead')}</small>
				</span>
			</summary>
			{#if profilePanelOpen}
				<div class="attention-list">
					{#each missingProfiles as document (document.document_id)}
						<div class="attention-row">
							<div>
								<strong
									><a
										href={resolve('/workspaces/[id]/documents/[document_id]', {
											id: workspaceId,
											document_id: document.document_id
										})}>{document.filename}</a
									></strong
								>
							</div>
							<button
								type="button"
								class="btn btn--ghost btn--small"
								disabled={preparationLoading}
								aria-label={`${$t('overview.currentModel.refreshProfile')} ${document.filename}`}
								on:click={() => prepareDocuments([document])}
								>{$t('overview.currentModel.refreshProfile')}</button
							>
						</div>
					{/each}
				</div>
			{/if}
		</details>
	{/if}

	{#if attentionDocuments.length}
		<details class="attention-panel">
			<summary>
				<span>
					<strong
						>{$t('overview.currentModel.attentionTitle', {
							count: attentionDocuments.length
						})}</strong
					>
					<small>{$t('overview.currentModel.attentionLead')}</small>
				</span>
			</summary>
			<div class="attention-list">
				{#each attentionDocuments as document (document.document_id)}
					<div class="attention-row">
						<div>
							<strong>{document.filename}</strong>
							<span>{documentStatus(document)}</span>
							{#if preparationFor(document.document_id)?.errors[0]}
								<small class="failure">{$t('overview.currentModel.preparationFailed')}</small>
							{/if}
						</div>
						<button
							class="btn btn--ghost btn--small"
							type="button"
							disabled={preparationLoading}
							on:click={() => prepareDocuments([document])}
						>
							{$t(
								document.status === 'failed' || document.status === 'partial_success'
									? 'overview.currentModel.retry'
									: 'overview.currentModel.prepare'
							)}
						</button>
					</div>
				{/each}
			</div>
		</details>
	{/if}
</section>

<style>
	.overview-page {
		width: min(1120px, 100%);
		margin: 0 auto;
		display: grid;
		gap: 20px;
	}

	.overview-heading,
	.header-actions,
	.upload-selection,
	.research-state,
	.research-state__actions,
	.active-progress,
	.attention-row {
		display: flex;
		align-items: center;
	}

	.export-panel {
		padding: 0;
		border-block: 1px solid var(--border-default);
	}

	.export-panel__summary {
		display: block;
		padding: 18px 4px;
		cursor: pointer;
	}

	.export-panel__summary > div {
		display: flex;
		justify-content: space-between;
		gap: 20px;
	}

	.export-panel h3 {
		margin: 0;
		font-size: 16px;
	}

	.export-panel p,
	.export-document small,
	.export-selection {
		color: var(--text-secondary);
		font-size: 12px;
		line-height: 1.5;
	}

	.export-panel__heading p {
		margin-top: 5px;
	}

	.export-panel__body {
		display: grid;
		gap: 12px;
	}

	.export-select-all,
	.export-document {
		display: flex;
		align-items: flex-start;
		gap: 9px;
		cursor: pointer;
	}

	.export-select-all {
		font-size: 13px;
		font-weight: 600;
	}

	.export-document-list {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
		gap: 8px 18px;
		max-height: 220px;
		padding: 10px 0;
		overflow-y: auto;
		border-block: 1px solid var(--border-default);
	}

	.export-document span {
		min-width: 0;
		display: grid;
		gap: 2px;
	}

	.export-document strong {
		overflow-wrap: anywhere;
		font-size: 13px;
	}

	.export-panel__actions {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 16px;
		flex-wrap: wrap;
	}

	.export-help {
		margin: 0;
	}

	.export-error {
		margin: 0;
		color: var(--danger-text, #b42318) !important;
	}

	.export-success {
		margin: 0;
		color: var(--success-text, #256346) !important;
	}

	.overview-heading,
	.research-state,
	.attention-row {
		justify-content: space-between;
	}

	.overview-heading {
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

	.overview-heading p,
	.research-state p,
	.attention-panel small {
		color: var(--text-secondary);
	}

	.overview-heading p {
		max-width: 720px;
		margin-top: 6px;
		line-height: 1.5;
	}

	.header-actions,
	.research-state__actions {
		flex-wrap: wrap;
		gap: 8px;
	}

	.file-input {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip: rect(0, 0, 0, 0);
	}

	.upload-selection,
	.state {
		padding: 10px 12px;
		border: 1px solid var(--border-default);
	}

	.upload-selection {
		justify-content: space-between;
		gap: 16px;
	}

	.state {
		color: var(--text-secondary);
	}

	.state--error,
	.failure {
		color: var(--danger-text, #b42318);
	}

	.state--notice {
		color: var(--success-text, #256346);
	}

	.research-state {
		min-height: 170px;
		gap: 32px;
		padding: 28px 0;
		border-bottom: 1px solid var(--border-default);
	}

	.research-state__copy {
		max-width: 680px;
	}

	.research-state h3 {
		font-size: 24px;
		line-height: 1.3;
	}

	.research-state p {
		margin-top: 8px;
		line-height: 1.6;
	}

	.active-progress {
		max-width: 560px;
		display: grid;
		gap: 8px;
		margin-top: 16px;
		padding-top: 12px;
		border-top: 1px solid var(--border-default);
		font-size: 13px;
	}

	.active-progress__header,
	.active-progress__meta {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 16px;
		min-width: 0;
	}

	.active-progress__meta {
		flex-wrap: wrap;
	}

	.active-progress__header strong {
		color: var(--text-primary);
		font-size: 15px;
	}

	.active-progress progress {
		width: 100%;
		accent-color: var(--accent-primary, #2563eb);
	}

	.active-progress__track {
		height: 8px;
		overflow: hidden;
		border-radius: 4px;
		background: var(--border-default);
	}

	.active-progress__track span {
		display: block;
		height: 100%;
		border-radius: inherit;
		background: var(--accent-primary, #2563eb);
		transition: width 180ms ease;
	}

	.active-progress__meta,
	.active-progress small {
		color: var(--text-secondary);
		font-size: 12px;
	}

	.active-progress small {
		overflow-wrap: anywhere;
	}

	.research-progress {
		display: grid;
		grid-template-columns: repeat(4, minmax(0, 1fr));
		border-block: 1px solid var(--border-default);
	}

	.research-progress > div {
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 14px 16px;
		border-right: 1px solid var(--border-default);
		color: var(--text-secondary);
	}

	.research-progress .actionable {
		position: relative;
	}

	.research-progress a {
		color: var(--info-text);
		text-decoration: underline;
		text-underline-offset: 3px;
	}

	.research-progress a::after {
		content: '';
		position: absolute;
		inset: 0;
	}

	.research-progress > div:last-child {
		border-right: 0;
	}

	.research-progress > div > span {
		display: grid;
		width: 24px;
		height: 24px;
		place-items: center;
		border: 1px solid currentColor;
		border-radius: 50%;
		font-size: 11px;
	}

	.research-progress > div.complete,
	.research-progress > div.active {
		color: var(--text-primary);
	}

	.research-progress > div.complete > span {
		border-color: #3a7d5d;
		background: #3a7d5d;
		color: white;
	}

	.research-progress div div {
		display: grid;
		gap: 2px;
	}

	.research-progress strong {
		font-size: 13px;
	}

	.research-progress small {
		font-size: 11px;
	}

	.attention-panel {
		border-block: 1px solid var(--border-default);
	}

	.attention-panel summary {
		cursor: pointer;
		padding: 16px 4px;
	}

	.attention-panel summary span {
		display: inline-grid;
		gap: 3px;
		margin-left: 8px;
	}

	.attention-list {
		border-top: 1px solid var(--border-default);
	}

	.attention-row {
		gap: 20px;
		padding: 12px 4px;
		border-bottom: 1px solid var(--border-default);
	}

	.attention-row:last-child {
		border-bottom: 0;
	}

	.attention-row > div {
		min-width: 0;
		display: grid;
		gap: 3px;
	}

	.attention-row strong,
	.attention-row small {
		overflow-wrap: anywhere;
	}

	.attention-row span,
	.attention-row small {
		font-size: 12px;
	}

	@media (max-width: 760px) {
		.overview-page {
			gap: 14px;
		}

		.overview-heading,
		.research-state,
		.upload-selection,
		.attention-row {
			align-items: stretch;
			flex-direction: column;
		}

		.header-actions,
		.research-state__actions {
			width: 100%;
		}

		.header-actions .btn,
		.research-state__actions .btn {
			flex: 1;
		}

		.research-state {
			min-height: 0;
			padding: 18px 0;
		}

		.research-state h3 {
			font-size: 20px;
		}

		.research-progress {
			grid-template-columns: 1fr 1fr;
		}

		.research-progress > div:nth-child(2) {
			border-right: 0;
		}

		.research-progress > div:nth-child(-n + 2) {
			border-bottom: 1px solid var(--border-default);
		}
	}
</style>
