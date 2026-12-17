<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { resolve } from '$app/paths';
	import { SvelteURLSearchParams } from 'svelte/reactivity';
	import { onDestroy } from 'svelte';
	import { ArrowLeft, RefreshCw } from '@lucide/svelte';
	import ObjectiveAnalysis from '../ObjectiveAnalysis.svelte';
	import FindingResults from '../../_components/FindingResults.svelte';
	import ExperimentResults from '../../_components/ExperimentResults.svelte';
	import { errorMessage } from '../../../../_shared/api';
	import { t } from '../../../../_shared/i18n';
	import {
		fetchExperimentAnalysis,
		fetchObjectiveDetail,
		type ExperimentAnalysisProjection,
		type ObjectiveDetail
	} from '../../../../_shared/researchView';

	let workspaceId = '';
	let objectiveId = '';
	let loadedKey = '';
	let objective: ObjectiveDetail | null = null;
	let projection: ExperimentAnalysisProjection | null = null;
	let loading = false;
	let error = '';
	let projectionError = '';
	let disposed = false;

	$: if ($page.params.id && $page.params.objective_id) {
		const key = $page.params.id + ':' + $page.params.objective_id;
		if (key !== loadedKey) {
			loadedKey = key;
			workspaceId = $page.params.id;
			objectiveId = $page.params.objective_id;
			void loadObjective();
		}
	}
	$: selectedFindingId = $page.url.searchParams.get('finding_id') ?? '';
	$: selectedFinding =
		projection?.findings.find((finding) => finding.finding_id === selectedFindingId) ?? null;

	onDestroy(() => {
		disposed = true;
	});

	async function loadObjective() {
		const key = loadedKey;
		loading = true;
		error = '';
		objective = null;
		projection = null;
		try {
			const result = await fetchObjectiveDetail(workspaceId, objectiveId);
			if (!disposed && key === loadedKey) await updateObjective(result);
		} catch (err) {
			if (!disposed && key === loadedKey) error = errorMessage(err);
		} finally {
			if (!disposed && key === loadedKey) loading = false;
		}
	}

	async function updateObjective(result: ObjectiveDetail) {
		if (result.workspace_id !== workspaceId || result.objective_id !== objectiveId) return;
		objective = result;
		const version = result.published_analysis_version;
		if (version === projection?.analysis_version) return;
		projectionError = '';
		projection = null;
		if (version === null) return;
		try {
			const data = await fetchExperimentAnalysis(workspaceId, objectiveId, version);
			if (!disposed && objective === result) projection = data;
		} catch (err) {
			if (!disposed && objective === result) projectionError = errorMessage(err);
		}
	}

	async function selectFinding(findingId: string) {
		const params = new SvelteURLSearchParams($page.url.searchParams);
		params.set('finding_id', findingId);
		await goto(
			resolve(
				`/workspaces/${encodeURIComponent(workspaceId)}/objectives/${encodeURIComponent(objectiveId)}?${params}`
			),
			{
				replaceState: true,
				keepFocus: true,
				noScroll: true
			}
		);
	}
</script>

<svelte:head><title>{objective?.question ?? $t('objectiveWorkspace.list')}</title></svelte:head>

{#if loading}
	<p class="state" aria-busy="true">{$t('objectiveWorkspace.loading')}</p>
{:else if error || !objective}
	<div class="state state--error" role="alert">
		<p>{error || $t('objectiveWorkspace.missingObjective')}</p>
		<button class="btn btn--ghost" type="button" on:click={() => void loadObjective()}>
			<RefreshCw size={16} />{$t('objectiveWorkspace.retry')}
		</button>
	</div>
{:else}
	<section class="objective-detail">
		<a class="back" href={resolve('/workspaces/[id]/objectives', { id: workspaceId })}>
			<ArrowLeft size={16} />{$t('objectiveWorkspace.list')}
		</a>
		<header>
			<div>
				<h1>{objective.question}</h1>
				<p>{objective.material_scope.join(' · ') || objective.objective_id}</p>
			</div>
			<span
				>{objective.published_analysis_version
					? `v${objective.published_analysis_version}`
					: $t(
							objective.confirmation_status === 'confirmed'
								? 'research.objectives.confirmed'
								: 'objectiveWorkspace.candidate'
						)}</span
			>
		</header>
		<dl class="summary">
			<div>
				<dt>{$t('research.objectives.labels.variables')}</dt>
				<dd>{objective.variables.join(', ') || '—'}</dd>
			</div>
			<div>
				<dt>{$t('research.objectives.labels.outcomes')}</dt>
				<dd>{objective.outcomes.join(', ') || '—'}</dd>
			</div>
			<div>
				<dt>{$t('research.objectives.labels.questionSources')}</dt>
				<dd>{objective.seed_document_ids.length}</dd>
			</div>
		</dl>
		<ObjectiveAnalysis {workspaceId} {objective} onUpdate={updateObjective} />
		{#if projectionError}
			<div class="state state--error" role="alert">
				<p>{projectionError}</p>
				<button class="btn btn--ghost" type="button" on:click={() => void loadObjective()}>
					<RefreshCw size={16} />{$t('objectiveWorkspace.retry')}
				</button>
			</div>
		{:else if projection}
			<FindingResults
				findings={projection.findings}
				{selectedFindingId}
				onSelectFinding={selectFinding}
			/>
			<ExperimentResults
				{projection}
				{workspaceId}
				{objectiveId}
				documentTitles={{}}
				findingId={selectedFinding?.finding_id ?? ''}
				selectionIds={selectedFinding?.selection_ids}
			/>
		{/if}
	</section>
{/if}

<style>
	.objective-detail {
		overflow-wrap: anywhere;
		grid-template-columns: minmax(0, 1fr);
		display: grid;
		gap: 20px;
		max-width: 1200px;
		margin: 0 auto;
	}
	.back {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		color: var(--brand-primary);
	}
	header {
		display: flex;
		justify-content: space-between;
		gap: 20px;
	}
	h1,
	header p {
		margin: 0;
	}
	header p {
		color: var(--text-secondary);
		margin-top: 6px;
	}
	header > span {
		color: var(--info-text);
		white-space: nowrap;
	}
	.summary {
		display: grid;
		grid-template-columns: repeat(3, minmax(0, 1fr));
		gap: 12px;
		margin: 0;
	}
	.summary div {
		border: 1px solid var(--border-default);
		border-radius: 10px;
		padding: 14px;
	}
	dt {
		color: var(--text-secondary);
		font-size: 12px;
	}
	dd {
		margin: 4px 0 0;
	}
	.state {
		padding: 36px 0;
	}
	.state--error {
		color: var(--danger-text, #b42318);
	}
	@media (max-width: 720px) {
		header {
			flex-direction: column;
			gap: 6px;
		}
		h1 {
			font-size: 22px;
		}
		.summary {
			grid-template-columns: 1fr;
		}
	}
</style>
