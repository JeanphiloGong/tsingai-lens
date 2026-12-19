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
	import ExperimentSourceLink from '../../_components/ExperimentSourceLink.svelte';
	import { downloadBlob, errorMessage } from '../../../../_shared/api';
	import { t } from '../../../../_shared/i18n';
	import {
		listWorkspaceDocuments,
		type WorkspaceDocument
	} from '../../../../_shared/workspaceDocuments';
	import {
		experimentAnalysisExportUrl,
		fetchExperimentAnalysis,
		fetchObjectiveDetail,
		type ExperimentAnalysisProjection,
		type ObjectiveDetail
	} from '../../../../_shared/researchView';

	type AnalysisRead = {
		version: number;
		published: boolean;
		data?: ExperimentAnalysisProjection;
		error?: string;
	};
	const formats = ['json', 'csv'] as const;
	let workspaceId = '';
	let objectiveId = '';
	let objective: ObjectiveDetail | null = null;
	let documents: Record<string, WorkspaceDocument> | null = null;
	let versions: AnalysisRead[] = [];
	let loading = false;
	let error = '';
	let downloading = '';
	let downloadError = '';
	let request: AbortController | undefined;

	$: if (
		$page.params.id &&
		$page.params.objective_id &&
		($page.params.id !== workspaceId || $page.params.objective_id !== objectiveId)
	) {
		workspaceId = $page.params.id;
		objectiveId = $page.params.objective_id;
		void loadObjective();
	}
	$: selectedFindingId = $page.url.searchParams.get('finding_id') ?? '';
	onDestroy(() => request?.abort());

	async function loadObjective() {
		request?.abort();
		request = new AbortController();
		const { signal } = request;
		loading = true;
		error = downloadError = downloading = '';
		objective = null;
		documents = null;
		versions = [];
		try {
			const result = await fetchObjectiveDetail(workspaceId, objectiveId, signal);
			if (!signal.aborted) updateObjective(result);
		} catch (err) {
			if (!signal.aborted) error = errorMessage(err);
		} finally {
			if (!signal.aborted) loading = false;
		}
	}

	function updateObjective(result: ObjectiveDetail) {
		if (result.workspace_id !== workspaceId || result.objective_id !== objectiveId) return;
		objective = result;
		const current = result.work_item?.analysis_version;
		const published = result.published_analysis_version;
		const next: AnalysisRead[] = [];
		if (current) next.push({ version: current, published: current === published });
		if (published && published !== current) next.push({ version: published, published: true });
		// Reuse the fixed version when only the Work Item stage changed.
		versions = next.map(
			(read) =>
				versions.find(
					(v) => v.version === read.version && v.published === read.published && !v.error
				) ?? read
		);
		for (const read of versions) if (next.includes(read)) void loadVersion(read);
		if (next.length && documents === null) void loadDocuments(result);
	}

	async function loadDocuments(result: ObjectiveDetail) {
		const signal = request?.signal;
		try {
			const { items } = await listWorkspaceDocuments(result.workspace_id);
			if (!signal?.aborted)
				documents = Object.fromEntries(items.map((doc) => [doc.document_id, doc]));
		} catch {
			// The fixed quotes remain readable if the current document list is unavailable.
			if (!signal?.aborted) documents = {};
		}
	}

	async function loadVersion(read: AnalysisRead) {
		try {
			const data = await fetchExperimentAnalysis(workspaceId, objectiveId, read.version);
			if (read.published && data.phase === 'abstained') throw new Error('error.requestFailed');
			read.data = data;
		} catch (err) {
			read.error = errorMessage(err);
		}
		if (versions.includes(read)) versions = [...versions];
	}

	async function download(version: number, format: (typeof formats)[number]) {
		if (downloading) return;
		const signal = request?.signal;
		downloading = `${version}-${format}`;
		downloadError = '';
		try {
			await downloadBlob(
				experimentAnalysisExportUrl(workspaceId, objectiveId, version, format),
				`experiment-analysis-${objectiveId}-${version}.${format}`,
				{ signal }
			);
		} catch (err) {
			if (!signal?.aborted) downloadError = errorMessage(err);
		} finally {
			if (!signal?.aborted) downloading = '';
		}
	}

	async function selectFinding(findingId: string) {
		const params = new SvelteURLSearchParams($page.url.searchParams);
		params.set('finding_id', findingId);
		await goto(
			resolve(
				`/workspaces/${encodeURIComponent(workspaceId)}/objectives/${encodeURIComponent(objectiveId)}?${params}`
			),
			{ replaceState: true, keepFocus: true, noScroll: true }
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
					? $t('objectiveWorkspace.publishedVersion', {
							version: objective.published_analysis_version
						})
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
		{#if downloadError}<p class="state--error" role="alert">{downloadError}</p>{/if}
		{#each versions as read (read.version)}
			{@const projection = read.data}
			{@const selected = projection?.findings.find(
				(finding) => finding.finding_id === selectedFindingId
			)}
			<section class="analysis-version" aria-labelledby={`analysis-${read.version}`}>
				<header>
					<h2 id={`analysis-${read.version}`}>
						{$t(
							read.published
								? 'objectiveWorkspace.stage.published'
								: 'objectiveWorkspace.stage.round'
						)} · v{read.version}
					</h2>
					{#if projection}
						<div class="exports">
							{#each formats as format (format)}
								<button
									class="btn btn--ghost"
									type="button"
									disabled={!!downloading}
									aria-busy={downloading === `${read.version}-${format}`}
									aria-label={`${$t('objectiveWorkspace.download')} ${format.toUpperCase()} v${read.version}`}
									on:click={() => void download(read.version, format)}
									>{format.toUpperCase()}</button
								>
							{/each}
						</div>
					{/if}
				</header>
				{#if read.error}
					<div class="state--error" role="alert">
						<p>{$t('objectiveWorkspace.unavailable')}</p>
						<button
							class="btn btn--ghost"
							type="button"
							on:click={() => {
								read.error = '';
								void loadVersion(read);
							}}>{$t('objectiveWorkspace.retry')}</button
						>
					</div>
				{:else if !projection}
					<p aria-busy="true">{$t('objectiveWorkspace.loading')}</p>
				{:else}
					{#if projection.projection_version === 'legacy-objective-analysis.v1'}
						<div class="decision decision--legacy" role="status">
							<strong>{$t('objectiveWorkspace.legacySnapshot')}</strong>
							<p>{$t('objectiveWorkspace.legacySnapshotNotice')}</p>
						</div>
						{#each projection.findings as finding (finding.finding_id)}
							<article class="decision">
								<h3>{finding.statement}</h3>
								{#each finding.limitations as limitation, index (index)}<p>{limitation}</p>{/each}
							</article>
						{/each}
						{#if projection.legacy_evidence?.length}
							<section class="legacy-evidence" aria-labelledby={`legacy-evidence-${read.version}`}>
								<h3 id={`legacy-evidence-${read.version}`}>
									{$t('objectiveWorkspace.legacyEvidence')}
								</h3>
								{#each projection.legacy_evidence as evidence, position (position)}
									<article class="legacy-evidence__item">
										{#if evidence.source_refs.length}
											{#each evidence.source_refs as source, index (index)}
												<div class="sources">
													<ExperimentSourceLink
														{workspaceId}
														{objectiveId}
														{source}
														{documents}
														{index}
													/>
												</div>
											{/each}
										{:else}
											<p>{evidence.source_excerpt || evidence.evidence_id}</p>
											<small>{$t('objectiveWorkspace.legacyEvidenceUnavailable')}</small>
										{/if}
									</article>
								{/each}
							</section>
						{/if}
					{/if}
					{#if projection.phase === 'abstained'}
						<div class="decision" role="status">
							<strong>{$t(`objectiveWorkspace.stage.${projection.disposition}`)}</strong>
							{#each projection.reasons ?? [] as reason, index (index)}<p>{reason}</p>{/each}
						</div>
					{/if}
					{#if projection.findings.length && projection.projection_version !== 'legacy-objective-analysis.v1'}
						<FindingResults
							findings={projection.findings}
							{selectedFindingId}
							onSelectFinding={selectFinding}
						/>
					{/if}
					{#if projection.selections.length}
						<ExperimentResults
							{projection}
							{workspaceId}
							{objectiveId}
							{documents}
							findingId={selected?.finding_id ?? ''}
							selectionIds={selected?.selection_ids}
						/>
					{/if}
					{#each projection.gaps ?? [] as gap (gap.gap_id)}
						<article class="gap">
							<h3>{gap.missing_evidence}</h3>
							<p>{gap.why_it_matters}</p>
							<dl>
								<dt>{$t('objectiveWorkspace.stage.criteria')}</dt>
								<dd>{gap.resolution_criteria}</dd>
								<dt>{$t('objectiveWorkspace.stage.basis')}</dt>
								<dd>{gap.document_ids.map((id) => documents?.[id]?.filename || id).join(' · ')}</dd>
							</dl>
						</article>
					{/each}
					{#each projection.coverage ?? [] as paper (paper.document_id)}
						<article class="paper-review">
							<h3>
								{documents?.[paper.document_id]?.filename || paper.document_id}
								<span>· {$t(`objectiveWorkspace.stage.${paper.status}`)}</span>
							</h3>
							<p>{paper.reason}</p>
							{#if paper.screening_note && paper.screening_note !== paper.reason}<p>
									{paper.screening_note}
								</p>{/if}
							{#if paper.observations.length}
								<ul>
									{#each paper.observations as note, i (i)}
										<li>
											{#if note.result_kind === 'simulated'}<span
													>{$t('objectiveWorkspace.stage.simulated')} ·
												</span>{/if}
											{note.statement}
											{#if paper.source_refs.length > 1}
												{#each note.source_refs as ref, j (j)}
													<sup
														>[{paper.source_refs.findIndex(
															(s) =>
																s.source_ref === ref.source_ref && s.source_kind === ref.source_kind
														) + 1}]</sup
													>
												{/each}
											{/if}
											<small>{note.limitations.join(' ')}</small>
										</li>
									{/each}
								</ul>
							{/if}
							<div class="sources">
								{#each paper.source_refs as source, index (index)}
									<div>
										<ExperimentSourceLink
											{workspaceId}
											{objectiveId}
											{source}
											{documents}
											{index}
										/>
									</div>
								{/each}
							</div>
						</article>
					{/each}
				{/if}
			</section>
		{/each}
	</section>
{/if}

<style>
	.objective-detail,
	.analysis-version {
		overflow-wrap: anywhere;
		grid-template-columns: minmax(0, 1fr);
		display: grid;
		gap: 20px;
	}
	.objective-detail {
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
		align-items: baseline;
		gap: 20px;
	}
	h1,
	h2,
	h3,
	header p,
	dl {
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
	h2 {
		font-size: 20px;
	}
	h3 {
		font-size: 16px;
	}
	.summary {
		display: grid;
		grid-template-columns: repeat(3, minmax(0, 1fr));
		gap: 12px;
	}
	.summary div {
		border: 1px solid var(--border-default);
		border-radius: 10px;
		padding: 14px;
	}
	dt,
	small,
	article span {
		color: var(--text-secondary);
		font-size: 14px;
		font-weight: 400;
	}
	dd {
		margin: 4px 0 0;
	}
	dd + dt {
		margin-top: 12px;
	}
	.exports,
	.sources {
		display: flex;
		flex-wrap: wrap;
		gap: 12px;
	}
	.sources > div {
		min-width: 0;
	}
	.analysis-version + .analysis-version,
	.paper-review {
		border-top: 1px solid var(--border-default);
		padding-top: 18px;
	}
	.decision,
	.gap,
	.paper-review {
		line-height: 1.6;
		max-width: 80ch;
	}
	.decision {
		border-inline-start: 3px solid var(--brand-primary);
		padding-inline-start: 12px;
	}
	.decision--legacy {
		border-inline-start-color: var(--info-text);
	}
	.legacy-evidence {
		display: grid;
		gap: 12px;
		max-width: 80ch;
	}
	.legacy-evidence__item {
		padding: 14px;
		border: 1px solid var(--border-default);
		border-radius: 8px;
		background: var(--bg-subtle);
	}
	.legacy-evidence__item p {
		margin: 0 0 10px;
		line-height: 1.6;
	}
	.decision p,
	.paper-review p {
		margin: 5px 0 0;
	}
	ul {
		padding-inline-start: 20px;
		margin: 12px 0;
	}
	li + li {
		margin-top: 10px;
	}
	small {
		display: block;
	}
	.state {
		padding: 36px 0;
	}
	.state--error {
		color: var(--danger-text);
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
		.exports button {
			min-height: 44px;
		}
	}
</style>
