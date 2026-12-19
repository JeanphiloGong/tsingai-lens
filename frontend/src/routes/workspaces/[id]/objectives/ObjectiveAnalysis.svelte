<script lang="ts">
	import { onDestroy } from 'svelte';
	import { resolve } from '$app/paths';
	import { ArrowRight, Play, RefreshCw } from '@lucide/svelte';
	import Button from '../../../_shared/Button.svelte';
	import { getApiErrorReason } from '../../../_shared/api';
	import { t } from '../../../_shared/i18n';
	import {
		fetchObjectiveDetail,
		type ObjectiveDetail,
		type ObjectiveSummary
	} from '../../../_shared/researchView';
	import {
		canRetryObjectiveStage,
		canRevalidateSelection,
		runObjectiveStage
	} from '../../../_shared/researchWorkItems';

	export let workspaceId: string;
	export let objective: ObjectiveSummary;
	export let inList = false;
	export let onUpdate: (next: ObjectiveDetail) => void;

	const stages: Record<string, string> = {
		defining_scope: 'reconstruct',
		reconstructing_experiments: 'reconstruct',
		selecting_experiments: 'select',
		synthesizing_findings: 'synthesize'
	};
	const diagnostics: Record<string, string> = {
		research_selection_binding_incomplete: 'binding',
		research_selection_experiment_unknown: 'reference',
		research_selection_reference_invalid: 'reference',
		research_selection_outcome_mismatch: 'outcome',
		research_finding_selection_unknown: 'reference',
		research_coverage_invalid: 'coverage',
		prepared_document_input_stale: 'input'
	};
	const prefix = 'objectiveWorkspace.stage.';
	let request: AbortController | undefined;
	let busy = false;
	let validating = false;
	let completed = 0;
	let warning = '';
	let refreshOnly = false;
	onDestroy(() => request?.abort());

	$: item = objective.work_item;
	$: published = objective.published_analysis_version;
	$: stage = item && stages[item.current_stage];
	$: task = item?.task_status;
	$: resume = task === 'accepted' || task === 'running';
	$: pendingDraft = task === 'completed' && !item?.blocked_reason;
	$: retry = item && canRetryObjectiveStage(item);
	$: revalidate = item && canRevalidateSelection(item);
	$: hasResults = published || item?.analysis_version;
	$: gated = item?.requires_user_confirmation || task === 'approval_required';
	$: canRun =
		item?.status === 'active' &&
		stage &&
		!gated &&
		item.error_code !== 'needs_reconciliation' &&
		(task === null || resume || retry || pendingDraft);
	$: action = refreshOnly
		? prefix + 'refresh'
		: retry
			? 'objectiveWorkspace.retryAnalysis'
			: resume
				? prefix + 'resume'
				: pendingDraft || stage !== 'reconstruct' || item?.revision
					? prefix + 'continue'
					: 'research.objectives.startAnalysis';
	$: message = (() => {
		if (busy)
			return validating
				? $t(prefix + 'validating')
				: completed
					? $t(prefix + 'steps', { count: completed })
					: $t(prefix + 'working');
		if (warning) return $t(prefix + warning);
		if (!item) return published ? '' : $t('objectiveWorkspace.analysisMissing');
		if (item.status === 'completed')
			return published && (item.analysis_version ?? objective.active_analysis_version) === published
				? ''
				: $t(prefix + 'noPublication');
		if (gated) return $t(prefix + 'approval');
		if (item.error_code === 'needs_reconciliation') return $t(prefix + 'reconcile');
		if (task === 'interrupted') return $t(prefix + 'interrupted');
		if (!canRun) return $t(prefix + 'blocked');
		if (item.blocked_reason) return $t(prefix + (diagnostics[item.blocked_reason] ?? 'invalid'));
		if (task === 'failed')
			return $t(
				item.error_code === 'provider_timeout' ? prefix + 'timeout' : 'objectiveWorkspace.failed'
			);
		if (task === 'cancelled') return $t(prefix + 'cancelled');
		if (pendingDraft) return $t(prefix + 'saved');
		return resume ? $t(prefix + 'resumeHint') : '';
	})();

	async function advance(checkDraft = false) {
		if (busy || (!refreshOnly && (!item || !canRun)) || (checkDraft && !revalidate)) return;
		const mode = checkDraft ? 'revalidate' : retry ? 'retry' : 'advance';
		const controller = new AbortController();
		request = controller;
		const { signal } = controller;
		const read = () => fetchObjectiveDetail(workspaceId, objective.objective_id, signal);
		busy = true;
		completed = 0;
		validating = checkDraft || pendingDraft;
		warning = '';
		try {
			const latest = await read();
			if (signal.aborted) return;
			const current = latest.work_item;
			// A stale button must never start another stage or retry a newly rejected draft.
			if (
				refreshOnly ||
				!current ||
				!item ||
				current.work_item_id !== item.work_item_id ||
				current.revision !== item.revision ||
				current.task_id !== item.task_id ||
				current.task_status !== item.task_status ||
				current.blocked_reason !== item.blocked_reason ||
				current.error_code !== item.error_code ||
				current.current_stage !== item.current_stage ||
				current.status !== 'active' ||
				current.requires_user_confirmation
			) {
				warning = refreshOnly ? '' : 'stale';
				refreshOnly = false;
				onUpdate(latest);
				return;
			}
			try {
				await runObjectiveStage(
					current,
					signal,
					(event) => {
						if (event.event === 'task.snapshot' && Array.isArray(event.operations))
							completed = event.operations.filter((op) => op?.status === 'succeeded').length;
						if (event.event === 'operation.completed') completed++;
						if (event.event === 'message.completed') validating = true;
					},
					mode
				);
			} catch (error) {
				if (signal.aborted) return;
				const reason = getApiErrorReason(error);
				warning =
					reason === 'prepared_document_input_stale'
						? 'input'
						: reason === 'research_revision_conflict'
							? 'stale'
							: 'down';
			}
			const updated = await read();
			if (signal.aborted) return;
			const next = updated.work_item;
			if (
				!next ||
				next.blocked_reason ||
				next.task_status === 'failed' ||
				next.revision !== current.revision
			)
				warning = '';
			refreshOnly = warning === 'down';
			onUpdate(updated);
		} catch {
			if (!signal.aborted) {
				refreshOnly = true;
				warning = 'down';
			}
		} finally {
			if (!signal.aborted) busy = false;
		}
	}
</script>

{#if stage || message || (inList && hasResults)}
	<div class="analysis-actions">
		<div class="analysis-state" role="status">
			{#if stage && item}
				<strong>{$t(prefix + stage)}</strong>
				<span>{$t(prefix + 'papers', { count: item.document_count })}</span>
			{/if}
			{#if message}<p class:warning={!busy && (warning || retry || !canRun)}>{message}</p>{/if}
		</div>
		{#if inList && hasResults}
			<a
				class="btn btn--ghost"
				href={resolve('/workspaces/[id]/objectives/[objective_id]', {
					id: workspaceId,
					objective_id: objective.objective_id
				})}
			>
				{$t(prefix + 'view')}
				<ArrowRight size={16} aria-hidden="true" />
			</a>
		{/if}
		{#if revalidate && !refreshOnly}
			<Button label={$t(prefix + 'revalidate')} disabled={busy} onClick={() => advance(true)} />
		{/if}
		{#if canRun || refreshOnly}
			<Button
				label={$t(action)}
				{busy}
				variant={revalidate && !refreshOnly ? 'quiet' : 'primary'}
				onClick={() => advance()}
			>
				{#if !busy}
					{#if refreshOnly || retry}<RefreshCw size={15} aria-hidden="true" />
					{:else if resume || pendingDraft || stage !== 'reconstruct'}<ArrowRight
							size={16}
							aria-hidden="true"
						/>
					{:else}<Play size={15} aria-hidden="true" />{/if}
				{/if}
			</Button>
		{/if}
	</div>
{/if}

<style>
	.analysis-actions {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 12px;
		padding-top: 14px;
		border-top: 1px solid var(--border-default);
	}
	.analysis-state {
		flex: 1 1 240px;
		min-width: 0;
		font-size: 14px;
		color: var(--text-secondary);
	}
	strong {
		color: var(--text-primary);
		margin-inline-end: 12px;
	}
	span {
		white-space: nowrap;
	}
	p {
		margin: 3px 0 0;
	}
	.warning {
		color: var(--warning-text);
	}
	@media (max-width: 520px) {
		.analysis-actions :global(.btn) {
			flex: 1 1 auto;
			min-height: 44px;
		}
	}
</style>
