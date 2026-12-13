<script lang="ts">
	import { Handle, Position, type Node, type NodeProps } from '@xyflow/svelte';
	import {
		BookOpen,
		FileText,
		FlaskConical,
		Network,
		Table2,
		Target,
		ChartNoAxesCombined,
		Lightbulb
	} from '@lucide/svelte';
	import { t } from '../../../_shared/i18n';
	import { graphStateLabel, type GraphNode } from '../../../_shared/workspaceGraph';

	let {
		data,
		sourcePosition = Position.Right,
		targetPosition = Position.Left
	}: NodeProps<Node<GraphNode & { branchCount: number }>> = $props();

	const kindKey = $derived(`workspaceGraph.nodeKinds.${data.kind}`);
	const icons: Record<string, typeof Network> = {
		workspace: Network,
		document: BookOpen,
		objective: Target,
		finding: Lightbulb,
		table: Table2,
		experiment: FlaskConical,
		variant: FlaskConical,
		measurement: ChartNoAxesCombined,
		comparison: ChartNoAxesCombined
	};
	const Icon = $derived(icons[data.kind] ?? FileText);
	const stateLabel = $derived(graphStateLabel(data, $t));
</script>

<Handle type="target" position={targetPosition} isConnectable={false} aria-hidden="true" />
<div class="node-card">
	<span class="node-card__kind"
		><Icon size={15} aria-hidden="true" />{$t(kindKey)}
		{#if data.branchCount}
			<span
				class="node-card__count"
				title={$t('workspaceGraph.branchCount', { count: data.branchCount })}
				>{data.branchCount}</span
			>
		{/if}
		{#if stateLabel}<span class="node-card__state" title={stateLabel}>{stateLabel}</span>{/if}
	</span>
	<strong class="node-card__name" title={data.name}>{data.name}</strong>
</div>
<Handle type="source" position={sourcePosition} isConnectable={false} aria-hidden="true" />

<style>
	.node-card {
		display: grid;
		width: 100%;
		height: 100%;
		align-content: center;
		gap: 5px;
		grid-template-columns: minmax(0, 1fr);
		padding: 8px 12px;
		border: 1px solid var(--border-strong);
		border-radius: 8px;
		background: linear-gradient(var(--surface-card), var(--surface-card)), var(--bg-page);
		cursor: pointer;
		color: var(--text-primary);
		transition:
			opacity var(--motion-fast) var(--ease-standard),
			border-color var(--motion-fast) var(--ease-standard),
			background-color var(--motion-fast) var(--ease-standard);
	}

	:global([data-muted='yes']:not(:focus-visible):not([aria-pressed='true'])) > .node-card {
		opacity: 0.8;
	}
	.node-card:hover,
	:global([aria-pressed='true']) > .node-card {
		border-color: var(--brand-primary);
	}

	:global([aria-pressed='true']) > .node-card {
		outline: 1px solid var(--brand-primary);
		background: linear-gradient(var(--brand-soft), var(--brand-soft)), var(--bg-page);
	}

	:global([aria-pressed='true']) > .node-card .node-card__kind,
	:global([aria-pressed='true']) > .node-card .node-card__state {
		color: var(--info-text);
	}

	.node-card__count {
		display: inline-grid;
		place-items: center;
		flex: none;
		min-width: 20px;
		height: 20px;
		padding-inline: 3px;
		border-radius: 10px;
		color: var(--info-text);
		background: var(--info-bg);
		font-variant-numeric: tabular-nums;
	}
	.node-card__state {
		margin-left: auto;
		font-weight: 400;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.node-card__kind {
		height: 20px;
		color: var(--text-secondary);
		white-space: nowrap;
		line-height: 1.25;
		display: flex;
		align-items: center;
		gap: 5px;
		font-weight: 700;
		font-size: 12px;
	}

	.node-card__name {
		overflow: hidden;
		font-size: 14px;
		line-height: 1.35;
		display: -webkit-box;
		line-clamp: 2;
		-webkit-line-clamp: 2;
		-webkit-box-orient: vertical;
		overflow-wrap: anywhere;
	}

	:global(.svelte-flow__node-workspaceObject .svelte-flow__handle) {
		opacity: 0;
	}
</style>
