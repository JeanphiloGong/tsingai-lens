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
	import { LocateFixed, LoaderCircle, Minus } from '@lucide/svelte';
	import { prefersReducedMotion } from 'svelte/motion';
	import { onDestroy, untrack } from 'svelte';
	import { createAttachmentKey } from 'svelte/attachments';
	import { SvelteMap, SvelteSet } from 'svelte/reactivity';
	import '@xyflow/svelte/dist/style.css';
	import { t } from '../../../_shared/i18n';
	import type { GraphEdge, GraphNode } from '../../../_shared/workspaceGraph';
	import WorkspaceGraphNode from './WorkspaceGraphNode.svelte';

	type Props = {
		initialView?: Viewport;
		onViewport: (view: Viewport) => void;
		nodes: GraphNode[];
		parent: Map<string, string>;
		edges: GraphEdge[];
		visible: Set<string>;
		highlighted: Set<string>;
		selectedId: string;
		focusId: string;
		onSelect: (nodeId: string) => void;
		onToggle: (id: string) => void;
		branchControl: (
			id: string
		) => { count: number; expanded: boolean; label: string; busy: boolean } | null;
	};

	let {
		initialView,
		onViewport,
		nodes,
		parent,
		edges,
		visible,
		highlighted,
		selectedId,
		focusId,
		onSelect,
		onToggle,
		branchControl
	}: Props = $props();

	const nodeTypes = { workspaceObject: WorkspaceGraphNode };
	const nodeWidth = 220;
	const nodeHeight = 78;
	let frameElement = $state<HTMLDivElement>();
	let width = $state(0);
	let height = $state(0);
	const vertical = $derived(width > 0 && width < 600);
	const viewport = useViewport();
	const { getEdge, getViewport, setViewport, setCenter } = useSvelteFlow();
	let hovered = $state('');
	const neighbors = $derived.by(() => {
		if (!hovered || !visible.has(hovered)) return null;
		const near = new SvelteSet([hovered]);
		for (const edge of edges) {
			if (edge.source === hovered) near.add(edge.target);
			if (edge.target === hovered) near.add(edge.source);
		}
		return near;
	});
	const arrival = createAttachmentKey();
	const ease = 'cubic-bezier(0.16, 1, 0.3, 1)';
	let previous: Set<string> | undefined;
	let entering: Set<string> | undefined;
	let pendingFocus = 0;
	let animations: Animation[] = [];
	function stopArrival() {
		entering = undefined;
		for (const animation of animations) animation.cancel();
		animations = [];
	}
	function interrupt() {
		if (pendingFocus) cancelAnimationFrame(pendingFocus);
		pendingFocus = 0;
		stopArrival();
	}
	onDestroy(interrupt);
	// Cards mount before Svelte Flow measures their handles and mounts the SVG paths.
	$effect.pre(() => {
		const ids = visible;
		const before = previous;
		stopArrival();
		if (before && !prefersReducedMotion.current) {
			entering = new Set([...ids].filter((id) => !before.has(id)));
		}
	});

	function introduceLink(group: SVGGElement) {
		if (!entering?.size) return;
		const edge = untrack(() => getEdge(group.dataset.id!));
		if (!edge || (!entering.has(edge.source) && !entering.has(edge.target))) return;
		const path = group.querySelector<SVGPathElement>('.svelte-flow__edge-path');
		if (!path) return;
		const length = path.getTotalLength();
		const start = entering.has(edge.source) ? -length : length;
		animations.push(
			path.animate(
				[
					{ strokeDasharray: `${length}`, strokeDashoffset: start },
					{ strokeDasharray: `${length}`, strokeDashoffset: 0 }
				],
				{ id: 'graph-link', duration: 160, easing: ease }
			)
		);
	}

	function introduceCard(wrapper: HTMLDivElement) {
		if (!entering?.has(wrapper.dataset.id!)) return;
		const card = wrapper.querySelector('.node-card');
		if (!card) return;
		const transform = untrack(() => vertical) ? 'translateY(-18px)' : 'translateX(-18px)';
		animations.push(
			card.animate(
				[
					{ opacity: 0.35, transform },
					{ opacity: 1, transform: 'none' }
				],
				{ id: 'graph-arrival', delay: 35, duration: 210, fill: 'backwards', easing: ease }
			)
		);
	}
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
		const slots = new SvelteMap<string, { column: number; row: number }>();
		const occupied = new SvelteSet<string>();
		return nodes.map((node): Node<GraphNode> => {
			const from = slots.get(parent.get(node.id) ?? '');
			const column = from ? from.column + 1 : 0;
			const base = from?.row ?? 0;
			let row = base;
			for (let i = 1; occupied.has(`${column}:${row}`); i++) {
				row = base + (i % 2 ? -1 : 1) * Math.ceil(i / 2);
			}
			occupied.add(`${column}:${row}`);
			slots.set(node.id, { column, row });
			return {
				id: node.id,
				data: node,
				type: 'workspaceObject',
				position: vertical ? { x: row * 244, y: column * 144 } : { x: column * 298, y: row * 96 },
				sourcePosition: vertical ? Position.Bottom : Position.Right,
				targetPosition: vertical ? Position.Top : Position.Left,
				width: nodeWidth,
				height: nodeHeight,
				hidden: !visible.has(node.id),
				ariaRole: 'button',
				ariaLabel: node.name,
				domAttributes: {
					[arrival]: introduceCard,
					get 'aria-pressed'() {
						return node.id === selectedId;
					},
					get 'data-muted'() {
						return neighbors && !neighbors.has(node.id) ? 'yes' : undefined;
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
					[arrival]: introduceLink,
					get 'data-trace'() {
						return edge.source === hovered || edge.target === hovered ? 'yes' : undefined;
					},
					get 'data-adjacent'() {
						return edge.source === selectedId || edge.target === selectedId ? 'yes' : undefined;
					}
				},
				style: `stroke:${color};stroke-width:${active ? 2.5 : 1.5}`,
				markerEnd: active ? { type: MarkerType.ArrowClosed, color } : undefined
			};
		})
	);
	function branchOffset({ position }: Node) {
		const { x, y, zoom } = viewport.current;
		if (zoom < 0.65) return null;
		const center = vertical
			? x + (position.x + nodeWidth / 2) * zoom
			: y + (position.y + nodeHeight / 2) * zoom;
		const end = vertical
			? y + (position.y + nodeHeight) * zoom
			: x + (position.x + nodeWidth) * zoom;
		const room = (vertical ? height : width) - end;
		if (center < 22 || center > (vertical ? width : height) - 22 || end < 0 || room < 0)
			return null;
		// Never flip a count into the preceding node's collapse target.
		return Math.max(-22, Math.min(0, room - 44));
	}

	function locate(id: string, zoom = 1, animate = true) {
		const target = positioned.find((item) => item.id === id && !item.hidden);
		if (!target) return;
		void setCenter(target.position.x + nodeWidth / 2, target.position.y + nodeHeight / 2, {
			zoom,
			...(animate ? motion : {})
		});
	}

	export function revealSelection() {
		cancelAnimationFrame(pendingFocus);
		pendingFocus = requestAnimationFrame(() => {
			pendingFocus = 0;
			locate(selectedId, getViewport().zoom);
		});
	}

	// Pan only as far as needed to reveal the new page. For a long branch,
	// start at its nearest end instead of shrinking the entire graph to fit.
	function revealBranch(added: Node[], anchor: Node) {
		const { x, y, zoom } = getViewport();
		const top = frameElement?.getBoundingClientRect().top ?? 0;
		const usable = vertical && top > 0 ? Math.min(height, Math.max(0, innerHeight - top)) : height;
		function offset(axis: 'x' | 'y', current: number, size: number, itemSize: number) {
			const start = anchor.position[axis] * zoom;
			const positions = added.map((node) => node.position[axis] * zoom);
			const low = Math.min(start, ...positions);
			const high = Math.max(start, ...positions);
			const end = size - itemSize * zoom;
			// Leave room for the next node's count on the same side as the open branch.
			const margin = axis === (vertical ? 'y' : 'x') ? 48 : 20;
			if (high - low <= end - 20 - margin) {
				return Math.max(20 - low, Math.min(current, end - margin - high));
			}
			const nearest = positions.reduce((a, b) =>
				Math.abs(a - start) <= Math.abs(b - start) ? a : b
			);
			if (Math.abs(nearest - start) > end - 40) return end / 2 - start;
			return (end - start - nearest) / 2;
		}
		void setViewport(
			{
				x: offset('x', x, width, nodeWidth),
				y: offset('y', y, usable || height, nodeHeight),
				zoom
			},
			motion
		);
	}

	$effect(() => {
		if (!width || !height || !visible.size) return;
		const ids = visible;
		const match = focusId;
		const frame = requestAnimationFrame(() => {
			const anchor =
				positioned.find((node) => node.id === selectedId && !node.hidden) ??
				positioned.find((item) => !item.hidden)!;
			const added = positioned.filter((n) => !n.hidden && !previous?.has(n.id));
			if (!previous && initialView) void setViewport(initialView);
			else if (previous && added.length) {
				if (!pendingFocus) revealBranch(added, anchor);
			} else if (match) locate(match, Math.max(1, getViewport().zoom));
			else if (!previous || ids === previous || !previous.has(anchor.id))
				locate(anchor.id, getViewport().zoom, !!previous);
			previous = ids;
		});
		return () => cancelAnimationFrame(frame);
	});
</script>

<div
	class="viewport"
	class:vertical
	bind:this={frameElement}
	onpointerdowncapture={interrupt}
	bind:clientWidth={width}
	bind:clientHeight={height}
	role="region"
	aria-label={$t('workspaceGraph.canvasLabel')}
>
	<SvelteFlow
		onnodepointerenter={({ node, event }) => {
			if (event.pointerType !== 'touch') hovered = node.id;
		}}
		onnodepointerleave={({ node }) => {
			if (hovered === node.id) hovered = '';
		}}
		onmovestart={(event) => {
			if (event) {
				hovered = '';
				interrupt();
			}
		}}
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
			if (node.id === selectedId && event.detail === 2) onToggle(node.id);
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
		{#each positioned as node (node.id)}
			{@const control = !node.hidden && branchControl(node.id)}
			{@const offset = control ? branchOffset(node) : null}
			{#if control && offset !== null}
				<NodeToolbar
					isVisible
					nodeId={node.id}
					position={vertical ? Position.Bottom : Position.Right}
					{offset}
				>
					<button
						type="button"
						class="branch-toggle nodrag nopan"
						title={control.count
							? `${control.label} · ${$t('workspaceGraph.branchCount', { count: control.count })}`
							: control.label}
						aria-label={`${control.label}: ${node.data.name}`}
						aria-expanded={control.expanded}
						aria-busy={control.busy}
						aria-disabled={control.busy}
						onclick={() => !control.busy && onToggle(node.id)}
					>
						<span aria-hidden="true">
							{#if control.busy}<LoaderCircle size={14} class="button-spinner" />
							{:else if control.expanded}<Minus size={14} strokeWidth={2.5} />
							{:else}{control.count}{/if}
						</span>
					</button>
				</NodeToolbar>
			{/if}
		{/each}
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
	/* Clip the drawing, leaving the controls below the vertical reading path. */
	.viewport.vertical {
		margin-bottom: 52px;
		overflow: visible;
	}
	.viewport.vertical :global(.svelte-flow) {
		overflow: visible;
	}
	.viewport.vertical :global(.svelte-flow__zoom) {
		overflow: clip;
	}
	.viewport.vertical :global(.svelte-flow__controls) {
		bottom: -44px;
		margin: 0 var(--space-2);
	}
	.viewport.vertical :global(.svelte-flow__attribution) {
		bottom: -35px;
		right: var(--space-2);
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
	.branch-toggle {
		display: grid;
		place-items: center;
		width: 44px;
		height: 44px;
		background: transparent;
		cursor: pointer;
	}
	.branch-toggle span {
		display: grid;
		place-items: center;
		min-width: 22px;
		height: 22px;
		padding-inline: 3px;
		border-radius: 11px;
		font-size: 12px;
		font-weight: 650;
		font-variant-numeric: tabular-nums;
		line-height: 1;
		border: 1px solid var(--brand-primary);
		background: linear-gradient(var(--surface-card), var(--surface-card)), var(--bg-page);
		color: var(--info-text);
	}
	.branch-toggle:hover span {
		background: var(--brand-primary);
		color: var(--on-brand);
	}
	.branch-toggle[aria-disabled='true'] {
		cursor: progress;
	}
	.branch-toggle:focus-visible {
		outline: none;
	}
	.branch-toggle:focus-visible span {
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
	.viewport :global(.svelte-flow__edge-path) {
		transition: stroke var(--motion-fast) var(--ease-standard);
	}
	.viewport :global(.svelte-flow__edge[data-trace='yes']) {
		--graph-wire: var(--brand-primary);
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
