<script lang="ts">
	import { Check, CircleAlert, LoaderCircle } from '@lucide/svelte';
	import type { TaskExecutionEvent } from '$lib/agent/api';

	export let events: TaskExecutionEvent[] = [];

	function operationEvent(event: TaskExecutionEvent) {
		return event.event.startsWith('operation.');
	}

	function label(event: TaskExecutionEvent) {
		if (event.event === 'operation.requested') return 'Preparing';
		if (event.event === 'operation.started') return 'Working';
		if (event.event === 'operation.completed') return 'Completed';
		if (event.event === 'operation.failed') return 'Failed';
		return 'Source';
	}

	function name(event: TaskExecutionEvent) {
		return typeof event.name === 'string' ? event.name.replaceAll('_', ' ') : label(event);
	}

	function detail(event: TaskExecutionEvent) {
		const value = event.summary ?? event.context;
		return typeof value === 'string' ? value : '';
	}

	function href(event: TaskExecutionEvent) {
		const source = event.source;
		return source && typeof source === 'object' && 'href' in source && typeof source.href === 'string'
			? source.href
			: '';
	}
</script>

{#if events.length}
	<div class="execution-trace" aria-label="Live research activity" data-testid="live-execution-trace">
		{#each events as event (event.sequence ?? `${event.event}-${event.operation_id ?? event.message_id ?? ''}`)}
			{#if operationEvent(event)}
				<div class="trace-item" class:failed={event.event === 'operation.failed'}>
					<span class="trace-icon" aria-hidden="true">
						{#if event.event === 'operation.failed'}<CircleAlert size={13} />
						{:else if event.event === 'operation.completed'}<Check size={13} />
						{:else}<LoaderCircle size={13} class="spinning" />{/if}
					</span>
					<span class="trace-copy">
						<strong>{label(event)} · {name(event)}</strong>
						{#if detail(event)}<small>{detail(event)}</small>{/if}
					</span>
				</div>
			{:else if event.event === 'message.citation' && href(event)}
				<a class="trace-citation" href={href(event)} target="_blank" rel="noreferrer">
					Supporting source
				</a>
			{/if}
		{/each}
	</div>
{/if}

<style>
	.execution-trace {
		display: grid;
		gap: 7px;
		margin: 0 0 10px;
		padding-left: 2px;
		border-left: 1px solid var(--border-subtle);
	}

	.trace-item,
	.trace-citation {
		display: flex;
		align-items: flex-start;
		gap: 8px;
		padding-left: 10px;
		color: var(--text-secondary);
		font-size: 12px;
		line-height: 1.35;
	}

	.trace-item.failed {
		color: var(--danger-text, var(--text-secondary));
	}

	.trace-icon {
		display: inline-grid;
		place-items: center;
		flex: 0 0 auto;
		margin-top: 2px;
		color: var(--brand-primary);
	}

	.trace-item.failed .trace-icon {
		color: var(--danger-text, var(--text-secondary));
	}

	.trace-copy {
		display: grid;
		gap: 2px;
	}

	.trace-copy strong {
		font-weight: 650;
		text-transform: capitalize;
	}

	.trace-copy small {
		color: var(--text-tertiary);
	}

	.trace-citation {
		width: fit-content;
		color: var(--brand-primary);
		text-decoration: underline;
		text-underline-offset: 2px;
	}

	:global(.spinning) {
		animation: trace-spin 1.2s linear infinite;
	}

	@keyframes trace-spin {
		to {
			transform: rotate(360deg);
		}
	}
</style>
