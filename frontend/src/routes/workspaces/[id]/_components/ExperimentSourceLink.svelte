<script lang="ts">
	import { resolve } from '$app/paths';
	import { ExternalLink } from '@lucide/svelte';
	import { t } from '../../../_shared/i18n';
	import type { ExperimentSource } from '../../../_shared/researchView';
	import type { WorkspaceDocument } from '../../../_shared/workspaceDocuments';

	export let workspaceId: string;
	export let objectiveId: string;
	export let findingId = '';
	export let source: ExperimentSource;
	export let documents: Record<string, WorkspaceDocument> | null;
	export let index: number;

	$: paper = documents?.[source.document_id];
	$: current =
		paper?.status === 'ready' &&
		!!paper.preparation_fingerprint &&
		paper.preparation_fingerprint === source.source_fingerprint;
	$: returnTo =
		resolve('/workspaces/[id]/objectives/[objective_id]', {
			id: workspaceId,
			objective_id: objectiveId
		}) + (findingId ? `?${new URLSearchParams({ finding_id: findingId })}` : '');
	$: query = new URLSearchParams({
		view: 'parsed-paper',
		source_ref: source.source_ref,
		quote: source.quote,
		return_to: returnTo
	});
</script>

{#if current}
	<a
		href={resolve(
			`/workspaces/${encodeURIComponent(workspaceId)}/documents/${encodeURIComponent(source.document_id)}?${query}`
		)}
		title={source.quote}
	>
		<ExternalLink size={14} aria-hidden="true" />
		{$t('objectiveWorkspace.stage.source')}
		{index + 1}
	</a>
{:else if documents}
	<p>{$t('objectiveWorkspace.stage.changed')}</p>
{/if}
{#if current}
	<details>
		<summary>{$t('objectiveWorkspace.stage.quote')}</summary>
		<blockquote>{source.quote}</blockquote>
	</details>
{:else}
	<blockquote>{source.quote}</blockquote>
{/if}

<style>
	a {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		min-height: 36px;
		color: var(--brand-primary);
	}
	p,
	summary,
	blockquote {
		margin: 4px 0;
		font-size: 13px;
		color: var(--text-secondary);
		overflow-wrap: anywhere;
	}
	summary {
		cursor: pointer;
	}
	blockquote {
		padding-inline-start: 12px;
		border-inline-start: 2px solid var(--border-strong);
	}
	@media (pointer: coarse) {
		a,
		summary {
			min-height: 44px;
		}
	}
</style>
