<script lang="ts">
	import { page } from '$app/stores';
	import { resolve } from '$app/paths';
	import { onDestroy } from 'svelte';
	import ObjectiveAnalysis from './ObjectiveAnalysis.svelte';
	import { errorMessage } from '../../../_shared/api';
	import { t } from '../../../_shared/i18n';
	import {
		fetchWorkspaceObjectives,
		type ObjectiveList,
		type ObjectiveSummary
	} from '../../../_shared/researchView';

	$: workspaceId = $page.params.id ?? '';
	let loadingRequest: AbortController | undefined;
	let objectiveList: ObjectiveList | null = null;
	let loading = false;
	let error = '';
	let query = '';

	$: if (workspaceId) {
		query = '';
		void loadObjectives(workspaceId);
	}

	$: objectives = (objectiveList?.objectives ?? []).filter((objective) => {
		const normalized = query.trim().toLocaleLowerCase();
		if (!normalized) return true;
		return [
			objective.question,
			...objective.material_scope,
			...objective.variables,
			...objective.outcomes
		]
			.join(' ')
			.toLocaleLowerCase()
			.includes(normalized);
	});

	onDestroy(() => loadingRequest?.abort());

	async function loadObjectives(id: string) {
		loadingRequest?.abort();
		loadingRequest = new AbortController();
		const { signal } = loadingRequest;
		loading = true;
		error = '';
		try {
			const result = await fetchWorkspaceObjectives(id, signal);
			if (!signal.aborted) objectiveList = result;
		} catch (err) {
			if (!signal.aborted) error = errorMessage(err);
		} finally {
			if (!signal.aborted) loading = false;
		}
	}

	function updateObjective(next: ObjectiveSummary) {
		if (objectiveList) {
			objectiveList.objectives = objectiveList.objectives.map((row) =>
				row.objective_id === next.objective_id ? next : row
			);
		}
	}
</script>

<svelte:head><title>{$t('objectiveWorkspace.list')}</title></svelte:head>

<section class="objectives-page">
	<header class="page-heading">
		<div>
			<h1>{$t('objectiveWorkspace.list')}</h1>
			<p>{$t('research.objectives.description')}</p>
		</div>
		<button
			class="btn btn--ghost"
			type="button"
			on:click={() => void loadObjectives(workspaceId)}
			disabled={loading}
		>
			{$t('research.objectives.refresh')}
		</button>
	</header>

	{#if loading}
		<p class="state" aria-busy="true">{$t('research.objectives.loading')}</p>
	{:else if error}
		<div class="state state--error" role="alert">
			<p>{error}</p>
			<button
				class="btn btn--ghost"
				type="button"
				on:click={() => void loadObjectives(workspaceId)}
			>
				{$t('objectiveWorkspace.retry')}
			</button>
		</div>
	{:else if !objectiveList?.objectives.length}
		<section class="empty-state">
			<h2>{$t('research.objectives.labels.noResearchObjectivesToConfirm')}</h2>
			<p>{$t('research.objectives.labels.noCandidatesCurrentlySatisfyTheMaterialScope')}</p>
		</section>
	{:else}
		<label class="objective-search">
			<span>{$t('research.objectives.search')}</span>
			<input bind:value={query} type="search" />
		</label>
		{#if !objectives.length}<p role="status">{$t('research.objectives.noMatch')}</p>{/if}
		<div class="objective-list">
			{#each objectiveList.objectives as objective (objective.objective_id)}
				<article class="objective-card" hidden={!objectives.includes(objective)}>
					<div class="objective-card__heading">
						<div>
							<h2>
								<a
									href={resolve('/workspaces/[id]/objectives/[objective_id]', {
										id: workspaceId,
										objective_id: objective.objective_id
									})}>{objective.question}</a
								>
							</h2>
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
					</div>
					<dl>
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
					<ObjectiveAnalysis {workspaceId} {objective} inList onUpdate={updateObjective} />
				</article>
			{/each}
		</div>
	{/if}
</section>

<style>
	.objectives-page {
		display: grid;
		gap: 20px;
		max-width: 1100px;
		margin: 0 auto;
	}
	.page-heading,
	.objective-card__heading {
		display: flex;
		justify-content: space-between;
		gap: 16px;
		align-items: flex-start;
	}
	.page-heading h1,
	.objective-card h2,
	.objective-card p,
	.objective-card dl {
		margin: 0;
	}
	.page-heading p {
		color: var(--text-secondary);
	}
	.objective-search {
		display: grid;
		gap: 6px;
		max-width: 420px;
	}
	.objective-search input {
		border: 1px solid var(--border-default);
		border-radius: 8px;
		padding: 9px 11px;
	}
	.objective-list {
		display: grid;
		gap: 12px;
	}
	.objective-card {
		border: 1px solid var(--border-default);
		border-radius: 12px;
		padding: 18px;
		display: grid;
		gap: 16px;
	}
	.objective-card[hidden] {
		display: none;
	}
	.objective-card,
	.objective-card__heading > div,
	.objective-card dl > div,
	.page-heading > div {
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.objective-card__heading span {
		color: var(--info-text);
		font-size: 13px;
		white-space: nowrap;
	}
	.objective-card h2 {
		font-size: 18px;
		line-height: 1.4;
	}
	.objective-card__heading p {
		margin-top: 4px;
		color: var(--text-secondary);
		font-size: 14px;
	}
	.objective-card dl {
		display: grid;
		grid-template-columns: repeat(3, minmax(0, 1fr));
		gap: 12px;
	}
	.objective-card dt {
		color: var(--text-secondary);
		font-size: 12px;
	}
	.objective-card dd {
		margin: 4px 0 0;
	}
	.state,
	.empty-state {
		padding: 36px 0;
	}
	.state--error {
		color: var(--danger-text, #b42318);
	}
	@media (max-width: 720px) {
		.objective-card dl {
			grid-template-columns: 1fr;
		}
	}
</style>
