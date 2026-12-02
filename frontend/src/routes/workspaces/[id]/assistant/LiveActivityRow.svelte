<script lang="ts">
	import { Check, CircleAlert, LoaderCircle } from '@lucide/svelte';
	import { t } from '../../../_shared/i18n';
	import { capabilityName } from '$lib/research/capabilityPresentation';
	import type { TaskExecutionEvent } from '$lib/agent/api';

	export let operation: TaskExecutionEvent;
	$: status = operation.event === 'operation.failed'
		? 'failed'
		: operation.event === 'operation.completed'
			? 'completed'
			: 'in_progress';
	$: name = capabilityName(
		typeof operation.name === 'string' ? operation.name : null,
		$t
	);
	$: summary = status !== 'failed' && typeof operation.summary === 'string'
		? operation.summary
		: typeof operation.context === 'string' && operation.context !== operation.name
			? operation.context
			: '';
	$: statusLabel = status === 'failed'
		? $t('researchAgent.capability.activityFailedOne', { count: 1 })
		: status === 'completed'
			? $t('researchAgent.capability.activityCompletedOne', { count: 1 })
			: operation.event === 'operation.requested'
				? $t('researchAgent.capability.activityPendingOne', { count: 1 })
				: $t('researchAgent.capability.activityInProgressOne', { count: 1 });
</script>

<div
	class="live-activity-row"
	class:failed={status === 'failed'}
	role="status"
	aria-live="polite"
	data-testid="live-activity-row"
	data-live-activity="true"
>
	<span class="activity-icon" aria-hidden="true">
		{#if status === 'failed'}<CircleAlert size={15} />
		{:else if status === 'completed'}<Check size={15} />
		{:else}<LoaderCircle size={15} class="spinning" />{/if}
	</span>
	<span class="activity-copy">
		<strong>{statusLabel}</strong>
		{#if name}<span>{name}</span>{/if}
		{#if summary}<small>{summary}</small>{/if}
	</span>
</div>

<style>
	.live-activity-row {
		display: flex;
		align-items: flex-start;
		gap: 8px;
		width: fit-content;
		max-width: min(760px, calc(100% - 48px));
		overflow-wrap: anywhere;
		margin: 0 0 12px 48px;
		padding: 6px 10px;
		border-left: 2px solid var(--brand-primary);
		color: var(--text-secondary);
		font-size: 12px;
		line-height: 1.35;
	}

	@media (max-width: 560px) {
		.live-activity-row {
			max-width: 100%;
			margin-left: 0;
		}
	}

	.live-activity-row.failed {
		border-left-color: var(--danger-text, var(--brand-primary));
		color: var(--danger-text, var(--text-secondary));
	}

	.activity-icon {
		display: inline-grid;
		place-items: center;
		flex: 0 0 auto;
		margin-top: 1px;
		color: var(--brand-primary);
	}

	.failed .activity-icon {
		color: var(--danger-text, var(--brand-primary));
	}

	.activity-copy {
		display: grid;
		gap: 2px;
	}

	.activity-copy strong {
		font-weight: 650;
	}

	.activity-copy span {
		color: var(--text-primary);
	}

	.activity-copy small {
		color: var(--text-tertiary);
	}

	:global(.spinning) {
		animation: live-activity-spin 1.2s linear infinite;
	}

	@keyframes live-activity-spin {
		to { transform: rotate(360deg); }
	}
</style>
