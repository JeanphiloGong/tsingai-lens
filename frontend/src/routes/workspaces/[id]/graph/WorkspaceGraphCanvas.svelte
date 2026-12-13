<script lang="ts">
	import {
		Background,
		ControlButton,
		Controls,
		MarkerType,
		NodeToolbar,
		Position,
		SvelteFlow,
		type Edge,
		type Node,
		type Viewport,
		useSvelteFlow,
		useViewport
	} from '@xyflow/svelte';
	import { LocateFixed, LoaderCircle, Plus } from '@lucide/svelte';
	import { prefersReducedMotion } from 'svelte/motion';
	import '@xyflow/svelte/dist/style.css';
	import { t } from '../../../_shared/i18n';
	import type { GraphEdge, GraphNode } from '../../../_shared/workspaceGraph';
	import WorkspaceGraphNode from './WorkspaceGraphNode.svelte';

	type Props = {
		initialView?: Viewport;
		onViewport: (view: Viewport) => void;
		nodes: GraphNode[];
		edges: GraphEdge[];
		visible: Set<string>;
		highlighted: Set<string>;
		selectedId: string;
		focusId: string;
		onSelect: (nodeId: string) => void;
		onExpand: () => void;
		expansionLabel: string;
		expansionLoading: boolean;
	};

	let {
		initialView,
		onViewport,
		nodes,
		edges,
		visible,
		highlighted,
		selectedId,
		focusId,
		onSelect,
		onExpand,
		expansionLabel,
		expansionLoading
	}: Props = $props();

	const nodeTypes = { workspaceObject: WorkspaceGraphNode };
	// Signed depths keep paper structure and published evidence on opposite sides.
	const depths: Record<string, number> = {
		workspace: 0,
		document: -1,
		section: -2,
		paragraph: -3,
		table: -3,
		figure: -3,
		objective: 1,
		finding: 2,
		experiment: 3,
		variant: 4,
		parameter: 5,
		test_condition: 5,
		measurement: 6,
		comparison: 6
	};
	const nodeWidth = 220;
	const nodeHeight = 78;
	let width = $state(0);
	let height = $state(0);
	const vertical = $derived(width > 0 && width < 600);
	const viewport = useViewport();
	const { getViewport, setViewport, setCenter } = useSvelteFlow();
	const motion = $derived({
		duration: prefersReducedMotion.current ? 0 : 180,
		interpolate: 'linear' as const
	});
	const fitOptions = $derived({ padding: '24px', maxZoom: 1, ...motion } as const);
	const ariaLabelConfig = $derived({
		'node.a11yDescription.default': $t('workspaceGraph.keyboard'),
		'controls.ariaLabel': $t('workspaceGraph.controls'),
		'controls.zoomIn.ariaLabel': $t('workspaceGraph.zoomIn'),
		'controls.zoomOut.ariaLabel': $t('workspaceGraph.zoomOut'),
		'controls.fitView.ariaLabel': $t('workspaceGraph.fitView')
	});

	const positioned = $derived.by(() => {
		const rows: Record<number, number> = {};
		const occupied = [...new Set(nodes.map((node) => Math.abs(depths[node.kind] ?? 6)))].sort(
			(a, b) => a - b
		);
		return nodes.map((node): Node<GraphNode> => {
			const depth = depths[node.kind] ?? 6;
			const column = occupied.indexOf(Math.abs(depth));
			const row = rows[depth] ?? 0;
			rows[depth] = row + 1;
			const lane = Math.sign(depth) * (row + 0.5);
			return {
				id: node.id,
				data: node,
				type: 'workspaceObject',
				position: vertical
					? { x: (depth ? lane + 0.5 : 0) * 244, y: column * 144 }
					: { x: column * 298, y: lane * 96 },
				sourcePosition: vertical ? Position.Bottom : Position.Right,
				targetPosition: vertical ? Position.Top : Position.Left,
				width: nodeWidth,
				height: nodeHeight,
				hidden: !visible.has(node.id),
				ariaRole: 'button',
				ariaLabel: node.name,
				domAttributes: {
					get 'aria-pressed'() {
						return node.id === selectedId;
					},
					get 'data-match'() {
						return node.id === focusId ? 'yes' : undefined;
					}
				}
			};
		});
	});

	const connections = $derived(
		edges.map((edge): Edge => {
			const active = highlighted.has(edge.id);
			const color = active ? 'var(--brand-primary)' : 'var(--graph-wire, var(--border-strong))';
			return {
				id: edge.id,
				source: edge.source,
				target: edge.target,
				type: 'smoothstep',
				ariaLabel: $t(`workspaceGraph.relations.${edge.kind}`),
				selectable: false,
				focusable: false,
				domAttributes: {
					get 'data-adjacent'() {
						return edge.source === selectedId || edge.target === selectedId ? 'yes' : undefined;
					}
				},
				style: `stroke:${color};stroke-width:${active ? 2.5 : 1.5}`,
				markerEnd: active ? { type: MarkerType.ArrowClosed, color } : undefined
			};
		})
	);
	const selected = $derived(positioned.find((node) => node.id === selectedId && !node.hidden));
	const expandSide = $derived.by(() => {
		const { x, y, zoom } = viewport.current;
		if (!selected || zoom < 0.65) return null;
		const { position } = selected;
		const cx = x + (position.x + nodeWidth / 2) * zoom;
		const cy = y + (position.y + nodeHeight / 2) * zoom;
		if (cx < 20 || cy < 20 || cx > width - 20 || cy > height - 20) return null;
		if (vertical) {
			const bottom = y + (position.y + nodeHeight) * zoom;
			return bottom + 48 <= height ? Position.Bottom : Position.Top;
		}
		const right = x + (position.x + nodeWidth) * zoom;
		return right + 48 <= width ? Position.Right : Position.Left;
	});

	function locate(id: string, zoom = 1, animate = true) {
		const target = positioned.find((item) => item.id === id && !item.hidden);
		if (!target) return;
		void setCenter(target.position.x + nodeWidth / 2, target.position.y + nodeHeight / 2, {
			zoom,
			...(animate ? motion : {})
		});
	}

	// Pan only as far as needed to reveal the new page. For a long branch,
	// start at its nearest end instead of shrinking the entire graph to fit.
	function revealBranch(added: Node[], anchor: Node, firstPage: boolean) {
		const { x, y, zoom } = getViewport();
		function offset(axis: 'x' | 'y', current: number, size: number, itemSize: number) {
			const start = anchor.position[axis] * zoom;
			const positions = added.map((node) => node.position[axis] * zoom);
			const low = Math.min(start, ...positions);
			const high = Math.max(start, ...positions);
			const end = size - itemSize * zoom;
			if (high - low <= end - 40) {
				if (firstPage) return (end - low - high) / 2;
				return Math.max(20 - low, Math.min(current, end - 20 - high));
			}
			const nearest = positions.reduce((a, b) =>
				Math.abs(a - start) <= Math.abs(b - start) ? a : b
			);
			if (Math.abs(nearest - start) > end - 40) return end / 2 - nearest;
			return (end - start - nearest) / 2;
		}
		void setViewport(
			{ x: offset('x', x, width, nodeWidth), y: offset('y', y, height, nodeHeight), zoom },
			motion
		);
	}

	let loaded = 0;
	$effect(() => {
		if (!width || !height || !visible.size) return;
		const count = nodes.length;
		const match = focusId;
		const frame = requestAnimationFrame(() => {
			const anchor = selected ?? positioned.find((item) => !item.hidden)!;
			// Merging by ID preserves the existing order and appends only new neighbors.
			const added = positioned.slice(loaded).filter((item) => !item.hidden);
			if (!loaded && initialView) void setViewport(initialView);
			else if (loaded && added.length) revealBranch(added, anchor, loaded === 1);
			else if (match) locate(match, Math.max(1, getViewport().zoom));
			else if (!loaded || count === loaded) locate(anchor.id, getViewport().zoom, !!loaded);
			loaded = count;
		});
		return () => cancelAnimationFrame(frame);
	});
</script>

<div
	class="viewport"
	bind:clientWidth={width}
	bind:clientHeight={height}
	role="region"
	aria-label={$t('workspaceGraph.canvasLabel')}
>
	<SvelteFlow
		onmove={(_, view) => onViewport(view)}
		nodes={positioned}
		edges={connections}
		{nodeTypes}
		{ariaLabelConfig}
		minZoom={0.1}
		elevateEdgesOnSelect={false}
		panOnScroll
		panOnScrollSpeed={1}
		zoomOnScroll={false}
		zoomOnDoubleClick={false}
		onnodeclick={({ event, node }) => {
			if (node.id === selectedId && event.detail === 2 && expansionLabel && !expansionLoading)
				onExpand();
		}}
		nodesDraggable={false}
		nodesConnectable={false}
		deleteKey={null}
		multiSelectionKey={null}
		selectionOnDrag={false}
		onnodeschange={(changes) => {
			const selections = changes.getByType('select');
			const chosen = selections.find((change) => change.selected);
			// The page owns selection for both keyboard and pointer input.
			for (const change of selections) changes.remove(change);
			if (chosen) onSelect(chosen.id);
		}}
	>
		<Background />
		{#if expansionLabel && expandSide}
			<NodeToolbar isVisible nodeId={selectedId} position={expandSide} offset={8}>
				<button
					type="button"
					class="expand nodrag nopan"
					title={expansionLabel}
					aria-label={expansionLabel}
					disabled={expansionLoading}
					onclick={onExpand}
				>
					{#if expansionLoading}<LoaderCircle size={18} class="button-spinner" />{:else}<Plus
							size={18}
						/>{/if}
				</button>
			</NodeToolbar>
		{/if}
		<Controls orientation="horizontal" showLock={false} fitViewOptions={fitOptions}>
			<ControlButton
				title={$t('workspaceGraph.locate')}
				aria-label={$t('workspaceGraph.locate')}
				disabled={!visible.has(selectedId)}
				onclick={() => locate(selectedId)}
			>
				<LocateFixed size={17} />
			</ControlButton>
		</Controls>
	</SvelteFlow>
</div>

<style>
	.viewport {
		--xy-background-color: var(--bg-page);
		--xy-background-pattern-color: var(--border-strong);
		--xy-controls-button-background-color: var(--surface-card);
		--xy-controls-button-background-color-hover: var(--brand-soft);
		--xy-controls-button-color: var(--text-primary);
		--xy-controls-button-color-hover: var(--brand-primary);
		--xy-controls-button-border-color: var(--border-default);
		--xy-attribution-background-color: var(--surface-card);
		min-width: 0;
		height: clamp(370px, calc(100dvh - 385px), 780px);
		overflow: hidden;
		border-top: 1px solid var(--border-default);
	}

	.viewport :global(.svelte-flow__edge) {
		pointer-events: none;
	}

	.viewport :global(.svelte-flow__controls) {
		margin: 12px;
		background: var(--bg-page);
		border-radius: 8px;
		overflow: hidden;
		box-shadow: var(--shadow-sm);
	}
	.viewport :global(.svelte-flow__controls-button) {
		width: 36px;
		height: 36px;
		color: var(--text-primary);
		background: var(--surface-card);
		cursor: pointer;
	}
	.viewport :global(.svelte-flow__controls-button:hover:not(:disabled)) {
		color: var(--info-text);
		background: var(--brand-soft);
	}
	.viewport :global(.svelte-flow__controls-button:disabled) {
		color: var(--text-disabled);
		cursor: default;
	}
	.viewport :global(.svelte-flow__controls-button .lucide) {
		fill: none;
		max-width: 17px;
		max-height: 17px;
	}
	.expand {
		display: grid;
		place-items: center;
		width: 36px;
		height: 36px;
		border-radius: 50%;
		background: var(--brand-primary);
		color: var(--on-brand);
		cursor: pointer;
	}
	.expand:hover {
		background: var(--brand-primary-hover);
	}
	.expand:disabled {
		cursor: progress;
	}
	.expand:focus-visible {
		outline: 2px solid var(--brand-primary);
		outline-offset: 2px;
	}
	.viewport :global(.svelte-flow__controls-button:focus-visible) {
		outline: 2px solid var(--brand-primary);
		outline-offset: -2px;
	}
	.viewport :global(.svelte-flow__edge[data-adjacent='yes']) {
		--graph-wire: var(--text-secondary);
	}
	.viewport :global(.svelte-flow__node[data-match='yes']) {
		outline: 2px dashed var(--brand-primary);
		outline-offset: 3px;
		border-radius: 8px;
	}

	.viewport :global(.svelte-flow__node:focus-visible) {
		outline: 2px solid var(--brand-primary);
		outline-offset: 3px;
		border-radius: 8px;
	}

	@media (max-width: 640px) {
		.viewport {
			height: clamp(345px, 48dvh, 460px);
		}
	}
</style>
