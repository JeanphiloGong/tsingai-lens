<script lang="ts">
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { getContext, tick, untrack } from 'svelte';
	import { SvelteMap, SvelteSet } from 'svelte/reactivity';
	import { authState } from '../../../_shared/authState';
	import {
		ArrowUpRight,
		ChevronLeft,
		ChevronRight,
		ChevronDown,
		ChevronUp,
		GitFork,
		LocateFixed,
		SlidersHorizontal,
		RefreshCw,
		Search,
		X
	} from '@lucide/svelte';
	import { SvelteFlowProvider, type Viewport } from '@xyflow/svelte';
	import { errorMessage, getApiErrorReason } from '../../../_shared/api';
	import { t } from '../../../_shared/i18n';
	import {
		graphStateLabel,
		readGraph,
		readNeighbors,
		readNodeDetail,
		type GraphDetail,
		type GraphEdge,
		type GraphPage,
		type NeighborDirection,
		type SourceLink,
		type SourceCitation
	} from '../../../_shared/workspaceGraph';
	import WorkspaceGraphCanvas from './WorkspaceGraphCanvas.svelte';

	const workspaceId = $derived(page.params.id ?? '');
	type Step = { id: string; direction: NeighborDirection; relation: string };
	type Place = {
		scope: string;
		steps: Step[];
		selected: string;
		view?: Viewport;
		groups?: Record<string, number>;
		folded?: string[];
	};
	const groupSize = 5;
	let selectedId = $state('');
	let branches = $state<Record<string, string[]>>({});
	let groups = $state<Record<string, number>>({});
	let folded = $state<string[]>([]);
	const group = $derived(groups[selectedId] ?? 0);
	const groupCount = $derived(Math.ceil((branches[selectedId]?.length ?? 0) / groupSize));
	const closed = $derived(folded.includes(selectedId));
	let toggleAfterDetail = $state(false);

	function rememberGroups() {
		matchIndex = 0;
		if (reading.place) {
			reading.place.groups = { ...groups };
			reading.place.folded = [...folded];
		}
	}

	function showGroup(index: number) {
		groups[selectedId] = index;
		folded = folded.filter((id) => id !== selectedId);
		rememberGroups();
	}

	function toggleFromCanvas(id: string) {
		if (id !== selectedId || detailError) {
			direction = 'both';
			void selectNode(id);
		}
		toggleBranch();
	}

	function toggleBranch() {
		if (expansionLoading) return;
		if (!groupCount) {
			// A double-click can arrive before the first click's detail request finishes.
			if (!detail) toggleAfterDetail = !detailError;
			else if (canExpand) void expand(Boolean(expansionError));
		} else if (closed) showGroup(group);
		else {
			folded.push(selectedId);
			rememberGroups();
		}
	}

	function addBranch(index: Record<string, string[]>, page: GraphPage) {
		const center = page.root_node_id;
		const seen = new SvelteSet(index[center] ?? []);
		for (const edge of page.edges) seen.add(edge.source === center ? edge.target : edge.source);
		index[center] = [...seen];
	}
	const reading = getContext<{ place?: Place }>('graph-reading');
	const scope = $derived(
		$authState.status === 'authenticated'
			? JSON.stringify([$authState.user?.user_id, workspaceId])
			: ''
	);
	const details = new SvelteMap<string, { value: GraphDetail; until: number }>();
	const degrees = new SvelteMap<string, number>();
	let initialView = $state<Viewport>();
	let graph = $state<GraphPage | null>(null);
	let detail = $state<GraphDetail | null>(null);
	let query = $state('');
	let matchIndex = $state(0);
	let inspector = $state<HTMLElement>();
	let title = $state<HTMLHeadingElement>();
	let canvas = $state<WorkspaceGraphCanvas>();
	let canvasSection = $state<HTMLElement>();
	type Visit = { id: string; groups: Record<string, number>; folded: string[] };
	let trail = $state<Visit[]>([]);
	let position = $state(-1);
	let previewError = $state('');

	function visit(id: string): Visit {
		return { id, groups: { ...groups }, folded: [...folded] };
	}

	function travel(to: number) {
		const dest = trail[to];
		if (!dest) return;
		trail[position] = visit(selectedId);
		position = to;
		groups = { ...dest.groups };
		folded = [...dest.folded];
		rememberGroups();
		openFromPanel(dest.id, true);
	}

	function openFromPanel(id: string, replay = false) {
		clearFilters();
		void selectNode(id, replay);
		void tick().then(() => {
			if (selectedId !== id) return;
			title?.focus({ preventScroll: true });
			title?.scrollIntoView({ block: 'nearest' });
			canvas?.revealSelection();
		});
	}

	function locateSelection() {
		canvasSection?.scrollIntoView({ block: 'nearest' });
		canvas?.revealSelection();
	}

	function connects(edge: GraphEdge, relation: string, target: string) {
		return (
			edge.kind === relation &&
			((edge.source === selectedId && edge.target === target) ||
				(edge.target === selectedId && edge.source === target))
		);
	}

	function follow(relation: string, target: string) {
		if (expansionLoading) return;
		if (
			(scene.reached.has(target) || branches[selectedId]?.includes(target)) &&
			edges.some((edge) => connects(edge, relation, target))
		) {
			openFromPanel(target);
			return;
		}
		resetExpansion();
		direction = 'both';
		edgeType = relation;
		void expand(false, target);
	}
	let kind = $state('');
	let chainOnly = $state(false);
	let direction = $state<NeighborDirection>('both');
	let edgeType = $state('');
	let cursors = $state<Record<string, string | null>>({});
	let rootError = $state('');
	let detailError = $state('');
	let expansionError = $state('');
	let expansionLoading = $state(false);
	let emptyExpansion = $state(false);
	let rootRequest: AbortController | undefined;
	let detailRequest: AbortController | undefined;
	let expansionRequest: AbortController | undefined;

	const nodes = $derived(graph?.nodes ?? []);
	const edges = $derived(graph?.edges ?? []);
	const selected = $derived(nodes.find((node) => node.id === selectedId));
	const scene = $derived.by(() => {
		const parent = new SvelteMap<string, string>();
		const queue = graph ? [graph.root_node_id] : [];
		const reached = new SvelteSet(queue);
		const hidden = new Set(folded);
		for (const center of queue) {
			if (hidden.has(center)) continue;
			const start = (groups[center] ?? 0) * groupSize;
			for (const id of (branches[center] ?? []).slice(start, start + groupSize)) {
				if (reached.has(id)) continue;
				reached.add(id);
				parent.set(id, center);
				queue.push(id);
			}
		}
		const byId = new Map(nodes.map((n) => [n.id, n]));
		return { parent, reached, items: queue.map((id) => byId.get(id)!) };
	});
	const kinds = $derived([...new Set(nodes.map((node) => node.kind))].sort());
	const finding = $derived(detail && 'finding' in detail ? detail : null);
	const highlighted = $derived(new Set(finding?.evidence_edge_ids ?? []));
	const canvasEdges = $derived(
		chainOnly ? edges.filter((edge) => highlighted.has(edge.id)) : edges
	);
	const visible = $derived.by(() => {
		const ids = new Set(
			scene.items.filter((node) => !kind || node.kind === kind).map((node) => node.id)
		);
		if (!chainOnly) return ids;
		const chain = new Set([
			selectedId,
			...canvasEdges.flatMap((edge) => [edge.source, edge.target])
		]);
		return new Set([...ids].filter((id) => chain.has(id)));
	});
	const visibleEdges = $derived(
		canvasEdges.filter((edge) => visible.has(edge.source) && visible.has(edge.target))
	);
	const term = $derived(query.trim().toLocaleLowerCase());
	const matches = $derived(
		term
			? nodes.filter((node) => visible.has(node.id) && node.name.toLocaleLowerCase().includes(term))
			: []
	);
	const focusId = $derived(matches[matchIndex]?.id ?? '');
	const expansionKey = $derived(JSON.stringify([selectedId, direction, edgeType]));
	const cursor = $derived(cursors[expansionKey]);
	function countConnections(result: GraphDetail) {
		const previews = Object.values(result.relations).flat();
		const total = Object.values(result.relation_counts).reduce((sum, count) => sum + count, 0);
		return (
			total -
			previews.length +
			new Set(previews.map((node) => node.id).filter((id) => id !== result.node.id)).size
		);
	}

	function countBranch(id: string) {
		return Math.max(0, (degrees.get(id) ?? 0) - Number(scene.parent.has(id)));
	}
	const branchCount = $derived(countBranch(selectedId));
	const matchingCount = $derived.by(() => {
		if (!edgeType) return branchCount;
		const from = scene.parent.get(selectedId);
		const back = from && edges.some((edge) => connects(edge, edgeType, from));
		return Math.max(0, (detail?.relation_counts[edgeType] ?? 0) - (back ? 1 : 0));
	});
	const canExpand = $derived(matchingCount > 0 && cursor !== null);
	const branchLabel = $derived(
		groupCount ? $t(closed ? 'workspaceGraph.reopen' : 'workspaceGraph.collapse') : ''
	);
	const expansionLabel = $derived(
		$t(
			expansionLoading
				? 'workspaceGraph.expanding'
				: expansionError
					? 'workspaceGraph.restart'
					: cursor
						? 'workspaceGraph.loadMore'
						: 'workspaceGraph.expand'
		)
	);

	function branchControl(id: string) {
		const selected = id === selectedId;
		const loaded = Boolean(branches[id]?.length);
		const expanded = loaded && !folded.includes(id);
		const count = countBranch(id);
		if (!expanded && !count) return null;
		if (selected && !loaded && detail && !canExpand) return null;
		const busy = selected && (expansionLoading || toggleAfterDetail);
		const label = loaded
			? $t(expanded ? 'workspaceGraph.collapse' : 'workspaceGraph.reopen')
			: selected
				? expansionLabel
				: $t('workspaceGraph.expand');
		return { count, expanded, busy, label };
	}

	// A complete two-hop read covers every direct neighbor of this center.
	// Keep only degrees: previewing a count must never add nodes or evidence edges.
	async function loadCounts(center: string, ids: string[], signal: AbortSignal) {
		try {
			const page = await readGraph(workspaceId, signal, {
				root_node_id: center,
				depth: 2,
				limit: 200
			});
			if (signal.aborted || page.root_node_id !== center) return;
			if (page.truncated) {
				// A partial graph cannot prove any particular node is a leaf.
				for (const id of ids) {
					if (degrees.has(id) || id === selectedId) continue;
					try {
						const result = await readNodeDetail(workspaceId, id, signal);
						if (signal.aborted) return;
						if (!degrees.has(id)) degrees.set(id, countConnections(result));
					} catch (error) {
						// A missing sibling must not prevent counts for the rest of the group.
						if (
							signal.aborted ||
							(getApiErrorReason(error) !== 'graph_node_not_found' && invalidate(error))
						)
							return;
					}
				}
				return;
			}
			const adjacent = new SvelteMap<string, Set<string>>();
			for (const { source, target } of page.edges) {
				if (source === target) continue;
				if (!adjacent.has(source)) adjacent.set(source, new SvelteSet());
				if (!adjacent.has(target)) adjacent.set(target, new SvelteSet());
				adjacent.get(source)!.add(target);
				adjacent.get(target)!.add(source);
			}
			for (const id of [center, ...(adjacent.get(center) ?? [])]) {
				if (!degrees.has(id)) degrees.set(id, adjacent.get(id)?.size ?? 0);
			}
		} catch (error) {
			// Counts are optional; selecting the node still reads its own detail.
			if (!signal.aborted && getApiErrorReason(error) !== 'graph_node_not_found') invalidate(error);
		}
	}

	$effect(() => {
		const ids = visible;
		const { parent } = scene;
		const request = new AbortController();
		untrack(() => {
			const pending = new SvelteMap<string, string[]>();
			for (const id of ids) {
				// On return the selected detail can belong to a child, not the root.
				if (degrees.has(id) || id === selectedId) continue;
				const center = parent.get(id) ?? id;
				if (!pending.has(center)) pending.set(center, []);
				pending.get(center)!.push(id);
			}
			for (const [center, children] of pending) void loadCounts(center, children, request.signal);
		});
		return () => request.abort();
	});

	$effect(() => {
		const id = workspaceId;
		const identity = scope;
		untrack(() => {
			if (identity) void loadRoot(id, true);
			else {
				reading.place = undefined;
				details.clear();
				degrees.clear();
				graph = detail = null;
			}
		});
		return () => {
			rootRequest?.abort();
			detailRequest?.abort();
			expansionRequest?.abort();
		};
	});

	function clearFilters() {
		query = '';
		matchIndex = 0;
		kind = '';
		chainOnly = false;
	}

	function stepMatch(delta: number) {
		matchIndex = (matchIndex + delta + matches.length) % matches.length;
	}

	function searchKey(event: KeyboardEvent) {
		if (event.isComposing || !matches.length) return;
		if (event.key === 'Enter') {
			event.preventDefault();
			void selectNode(focusId);
		} else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
			event.preventDefault();
			stepMatch(event.key === 'ArrowDown' ? 1 : -1);
		}
	}

	function resetExpansion() {
		toggleAfterDetail = false;
		previewError = '';
		expansionRequest?.abort();
		expansionLoading = false;
		expansionError = '';
		emptyExpansion = false;
	}

	function mergePage(current: GraphPage, result: GraphPage): GraphPage {
		const byNode = new Map([...current.nodes, ...result.nodes].map((node) => [node.id, node]));
		const byEdge = new Map([...current.edges, ...result.edges].map((edge) => [edge.id, edge]));
		return { ...current, nodes: [...byNode.values()], edges: [...byEdge.values()] };
	}

	function invalidate(error: unknown) {
		const reason = getApiErrorReason(error);
		if (reason === 'graph_node_not_found' && graph && selectedId !== graph.root_node_id) {
			void loadRoot(workspaceId);
			return true;
		}
		if (reason !== 'workspace_not_found' && reason !== 'permission_denied') return false;
		detailRequest?.abort();
		resetExpansion();
		reading.place = undefined;
		details.clear();
		degrees.clear();
		graph = detail = null;
		rootError = errorMessage(error);
		return true;
	}

	async function loadRoot(id: string, restore = false) {
		const saved = restore && reading.place?.scope === scope ? reading.place : undefined;
		reading.place = undefined;
		details.clear();
		degrees.clear();
		initialView = undefined;
		trail = [];
		position = -1;
		branches = {};
		groups = {};
		folded = [];
		rootRequest?.abort();
		detailRequest?.abort();
		resetExpansion();
		clearFilters();
		graph = null;
		detail = null;
		selectedId = '';
		direction = 'both';
		edgeType = '';
		cursors = {};
		rootError = '';
		detailError = '';
		const request = new AbortController();
		rootRequest = request;
		try {
			const result = await readGraph(id, request.signal);
			if (request.signal.aborted) return;
			let fresh = result;
			const next: Record<string, string | null> = {};
			const restored: Record<string, string[]> = {};
			for (const step of saved?.steps ?? []) {
				const key = JSON.stringify([step.id, step.direction, step.relation]);
				if (next[key] === null || !fresh.nodes.some((n) => n.id === step.id)) {
					void loadRoot(id);
					return;
				}
				const part = await readNeighbors(id, step.id, request.signal, {
					direction: step.direction,
					edge_types: step.relation,
					cursor: next[key] ?? undefined
				});
				if (request.signal.aborted) return;
				fresh = mergePage(fresh, part);
				addBranch(restored, part);
				next[key] = part.next_cursor;
			}
			if (saved && fresh.nodes.some((n) => n.id === saved.selected)) {
				reading.place = saved;
				initialView = saved.view;
				graph = fresh;
				branches = restored;
				folded = saved.folded ?? [];
				for (const [center, index] of Object.entries(saved.groups ?? {})) {
					if (index * groupSize < (restored[center]?.length ?? 0)) groups[center] = index;
				}
				if (!scene.reached.has(saved.selected)) {
					void loadRoot(id);
					return;
				}
				cursors = next;
				void selectNode(saved.selected);
			} else {
				reading.place = { scope, steps: [], selected: result.root_node_id };
				graph = result;
				void selectNode(result.root_node_id);
			}
		} catch (error) {
			if (request.signal.aborted) return;
			if (
				saved &&
				['graph_node_not_found', 'invalid_graph_cursor'].includes(getApiErrorReason(error) ?? '')
			) {
				void loadRoot(id);
			} else rootError = errorMessage(error);
		}
	}

	async function selectNode(id: string, replay = false) {
		if (id === selectedId && !detailError) return;
		if (!replay && id !== selectedId) {
			if (position >= 0) trail[position] = visit(selectedId);
			// A preview may reveal a different group. Back must restore the one we left.
			if (!scene.reached.has(id)) {
				const index = branches[selectedId]?.indexOf(id) ?? -1;
				if (index >= 0) showGroup(Math.floor(index / groupSize));
			}
			trail = [...trail.slice(0, position + 1), visit(id)].slice(-40);
			position = trail.length - 1;
		}
		detailRequest?.abort();
		resetExpansion();
		selectedId = id;
		if (reading.place) reading.place.selected = id;
		inspector?.scrollTo(0, 0);
		edgeType = '';
		if (chainOnly) matchIndex = 0;
		chainOnly = false;
		detailError = '';
		const hit = details.get(id);
		if (
			hit &&
			hit.until > Date.now() &&
			hit.value.node.state === selected?.state &&
			hit.value.node.name === selected?.name
		) {
			detail = hit.value;
			return;
		}
		details.delete(id);
		detail = null;
		const request = new AbortController();
		detailRequest = request;
		try {
			const result = await readNodeDetail(workspaceId, id, request.signal);
			if (request.signal.aborted) return;
			detail = result;
			degrees.set(id, countConnections(result));
			if (['workspace', 'document'].includes(result.node.kind)) {
				if (details.size >= 32) details.delete(details.keys().next().value!);
				details.set(id, { value: result, until: Date.now() + 15_000 });
			}
			if (toggleAfterDetail) {
				toggleAfterDetail = false;
				toggleBranch();
			}
		} catch (error) {
			if (request.signal.aborted) return;
			toggleAfterDetail = false;
			if (!invalidate(error)) detailError = errorMessage(error);
		}
	}

	async function expand(restart = false, target?: string) {
		if (!graph || !selected || expansionLoading || (!target && !restart && cursor === null)) return;
		const key = expansionKey;
		const request = new AbortController();
		expansionRequest = request;
		expansionLoading = true;
		previewError = '';
		expansionError = '';
		emptyExpansion = false;
		try {
			const result = await readNeighbors(workspaceId, selected.id, request.signal, {
				direction,
				edge_types: edgeType,
				cursor: restart || target ? undefined : (cursor ?? undefined)
			});
			if (request.signal.aborted || key !== expansionKey) return;
			if (
				target &&
				(!result.nodes.some((n) => n.id === target) ||
					!result.edges.some((edge) => connects(edge, edgeType, target)))
			) {
				previewError = $t('workspaceGraph.relationChanged');
				details.delete(selectedId);
				return;
			}
			// Only the neighbor response can confirm the direction of a filtered read.
			const from = scene.parent.get(selectedId);
			if (
				!target &&
				!groupCount &&
				!result.next_cursor &&
				result.edges.every((edge) => edge.source === from || edge.target === from)
			) {
				cursors[key] = null;
				emptyExpansion = true;
				return;
			}
			graph = mergePage(graph, result);
			const previous = branches[selectedId]?.length ?? 0;
			addBranch(branches, result);
			const first = result.edges[0];
			if (first && !target) {
				const other = first.source === selectedId ? first.target : first.source;
				const ids = branches[selectedId];
				const start = ids.length > previous ? previous : ids.indexOf(other);
				showGroup(Math.floor(start / groupSize));
			}
			if (reading.place) {
				if (restart || (target && cursor !== undefined) || reading.place.steps.length >= 12)
					reading.place = undefined;
				else reading.place.steps.push({ id: selected.id, direction, relation: edgeType });
			}
			cursors[key] = result.next_cursor;
			emptyExpansion = !result.edges.length;
			if (target) openFromPanel(target);
		} catch (error) {
			if (!request.signal.aborted && key === expansionKey && !invalidate(error)) {
				expansionError = errorMessage(error);
			}
		} finally {
			if (!request.signal.aborted) expansionLoading = false;
		}
	}

	function sourceHref(source: SourceLink): `/workspaces/${string}` {
		const params = new URLSearchParams({
			view: 'parsed-paper',
			source_ref: source.source_ref,
			source_version: source.source_version
		});
		return `/workspaces/${encodeURIComponent(workspaceId)}/documents/${encodeURIComponent(source.document_id)}?${params}`;
	}
</script>

<svelte:head><title>{$t('workspaceGraph.title')}</title></svelte:head>

{#snippet sourceRow(source: SourceLink | SourceCitation)}
	<div class="source">
		{#if source.unavailable_reason}
			<strong>{source.name}</strong>
			<p class="warning" role="status">
				{$t(`workspaceGraph.sourceStates.${source.unavailable_reason}`)}
			</p>
		{:else}
			<a href={resolve(sourceHref(source))}
				>{source.name}<ArrowUpRight size={15} aria-hidden="true" /></a
			>
		{/if}
		{#if source.page !== null}<small>{$t('workspaceGraph.page', { page: source.page })}</small>{/if}
		{#if 'quote' in source && source.quote}<blockquote>{source.quote}</blockquote>{/if}
	</div>
{/snippet}

<section class="graph-page" aria-labelledby="graph-title">
	<header class="graph-heading">
		<h1 id="graph-title">{$t('workspaceGraph.title')}</h1>
		{#if graph}
			<span class="count"
				>{$t('workspaceGraph.visibleCount', {
					nodes: visible.size,
					edges: visibleEdges.length
				})}</span
			>
			<button
				class="tool"
				type="button"
				title={$t('workspaceGraph.refresh')}
				aria-label={$t('workspaceGraph.refresh')}
				onclick={() => loadRoot(workspaceId)}
			>
				<RefreshCw size={16} aria-hidden="true" />
			</button>
		{/if}
	</header>
	{#if rootError}
		<div class="notice" role="alert">
			{rootError}
			<button type="button" class="btn btn--ghost" onclick={() => loadRoot(workspaceId)}
				>{$t('workspaceGraph.retry')}</button
			>
		</div>
	{:else if !graph}
		<p role="status">{$t('workspaceGraph.loading')}</p>
	{:else}
		<div class="graph-body">
			<section
				bind:this={canvasSection}
				class="canvas"
				aria-label={$t('workspaceGraph.filtersLabel')}
			>
				<div class="toolbar">
					<div class="search">
						<Search size={16} aria-hidden="true" />
						<input
							type="search"
							aria-label={$t('workspaceGraph.searchLabel')}
							placeholder={$t('workspaceGraph.searchPlaceholder')}
							bind:value={query}
							oninput={() => (matchIndex = 0)}
							onkeydown={searchKey}
						/>
						{#if matches.length}
							<span class="match-count" role="status">{matchIndex + 1} / {matches.length}</span>
							{#if matches.length > 1}
								<button
									type="button"
									aria-label={$t('workspaceGraph.previousMatch')}
									title={$t('workspaceGraph.previousMatch')}
									onclick={() => stepMatch(-1)}><ChevronUp size={16} /></button
								>
								<button
									type="button"
									aria-label={$t('workspaceGraph.nextMatch')}
									title={$t('workspaceGraph.nextMatch')}
									onclick={() => stepMatch(1)}><ChevronDown size={16} /></button
								>
							{/if}
						{/if}
					</div>
					<select
						bind:value={kind}
						onchange={() => (matchIndex = 0)}
						aria-label={$t('workspaceGraph.nodeTypeLabel')}
					>
						<option value="">{$t('workspaceGraph.allNodeTypes')}</option>
						{#each kinds as item (item)}<option value={item}
								>{$t(`workspaceGraph.nodeKinds.${item}`)}</option
							>{/each}
					</select>
					{#if highlighted.size}
						<label class="toggle">
							<input type="checkbox" onchange={() => (matchIndex = 0)} bind:checked={chainOnly} />
							{$t('workspaceGraph.evidenceOnly')}
						</label>
					{/if}
					{#if kind || chainOnly}
						<button
							class="tool"
							type="button"
							title={$t('workspaceGraph.clearFilters')}
							aria-label={$t('workspaceGraph.clearFilters')}
							onclick={clearFilters}
						>
							<X size={16} aria-hidden="true" />
						</button>
					{/if}
				</div>
				{#if selected && !visible.has(selected.id)}
					<div class="notice" role="status">
						{$t('workspaceGraph.selectedHidden')}
						<button type="button" class="clear" onclick={clearFilters}
							>{$t('workspaceGraph.clearFilters')}</button
						>
					</div>
				{/if}
				{#if !visible.size}
					<p class="notice" role="status">{$t('workspaceGraph.noVisible')}</p>
				{:else}
					{#if term && !focusId}<p class="notice" role="status">
							{$t('workspaceGraph.noMatches')}
						</p>{/if}
					<SvelteFlowProvider>
						<WorkspaceGraphCanvas
							bind:this={canvas}
							{initialView}
							onViewport={(view) => {
								if (reading.place) reading.place.view = { ...view };
							}}
							nodes={scene.items}
							parent={scene.parent}
							edges={visibleEdges}
							{visible}
							{highlighted}
							{selectedId}
							{focusId}
							onSelect={selectNode}
							onToggle={toggleFromCanvas}
							{branchControl}
						/>
					</SvelteFlowProvider>
				{/if}
			</section>
			<aside bind:this={inspector} aria-label={$t('workspaceGraph.detailTitle')}>
				<header class="detail-heading">
					<button
						type="button"
						class="tool"
						aria-label={$t('workspaceGraph.back')}
						title={$t('workspaceGraph.back')}
						disabled={position < 1}
						onclick={() => travel(position - 1)}><ChevronLeft size={17} /></button
					>
					<button
						type="button"
						class="tool"
						aria-label={$t('workspaceGraph.forward')}
						title={$t('workspaceGraph.forward')}
						disabled={position + 1 >= trail.length}
						onclick={() => travel(position + 1)}><ChevronRight size={17} /></button
					>
					{#if selected}<span>{$t(`workspaceGraph.nodeKinds.${selected.kind}`)}</span>{/if}
					<button
						type="button"
						class="tool"
						aria-label={$t('workspaceGraph.showSelection')}
						title={$t('workspaceGraph.showSelection')}
						disabled={!visible.has(selectedId)}
						onclick={locateSelection}><LocateFixed size={17} /></button
					>
				</header>
				<h2 class="node-title" bind:this={title} tabindex="-1">
					{#key selectedId}<span>{selected?.name}</span>{/key}
				</h2>
				{#snippet actions()}
					{#if groupCount}
						<div class="branch-tools">
							<button
								type="button"
								class="clear"
								aria-expanded={!closed}
								disabled={expansionLoading}
								onclick={toggleBranch}
							>
								{branchLabel}
							</button>
							{#if groupCount > 1 && !closed}
								<button
									type="button"
									class="tool"
									disabled={group === 0 || expansionLoading}
									title={$t('workspaceGraph.prevGroup')}
									aria-label={$t('workspaceGraph.prevGroup')}
									onclick={() => showGroup(group - 1)}><ChevronLeft size={16} /></button
								>
								<span>{group + 1} / {groupCount}</span>
								<button
									type="button"
									class="tool"
									disabled={group + 1 === groupCount || expansionLoading}
									title={$t('workspaceGraph.nextGroup')}
									aria-label={$t('workspaceGraph.nextGroup')}
									onclick={() => showGroup(group + 1)}><ChevronRight size={16} /></button
								>
							{/if}
						</div>
					{/if}
					<div class="expansion" hidden={!branchCount && !groupCount && !expansionError}>
						<details>
							<summary
								><SlidersHorizontal size={15} />{$t('workspaceGraph.options')}<ChevronDown
									size={15}
								/></summary
							>
							<div class="choices">
								<label
									>{$t('workspaceGraph.directionLabel')}
									<select
										bind:value={direction}
										disabled={expansionLoading}
										onchange={resetExpansion}
									>
										{#each ['both', 'out', 'in'] as option (option)}<option value={option}
												>{$t(`workspaceGraph.directions.${option}`)}</option
											>{/each}
									</select>
								</label>
								<label
									>{$t('workspaceGraph.edgeTypeLabel')}
									<select
										bind:value={edgeType}
										disabled={expansionLoading}
										onchange={resetExpansion}
									>
										<option value="">{$t('workspaceGraph.allRelations')}</option>
										{#each Object.keys(detail?.relation_counts ?? {}).sort() as relation (relation)}
											<option value={relation}
												>{$t(`workspaceGraph.relationGroups.${relation}`)}</option
											>
										{/each}
									</select>
								</label>
							</div>
						</details>
						{#if expansionError}
							<p role="alert">{expansionError}</p>
							<button type="button" class="btn btn--ghost" onclick={() => expand(true)}>
								<RefreshCw size={16} aria-hidden="true" />{$t('workspaceGraph.restart')}
							</button>
						{:else if !canExpand}
							<p role="status">
								{$t(
									emptyExpansion || !matchingCount || !groupCount
										? 'workspaceGraph.empty'
										: 'workspaceGraph.expanded'
								)}
							</p>
						{:else}
							<button
								type="button"
								class="btn btn--primary"
								disabled={expansionLoading || !selected}
								onclick={() => expand()}
							>
								<GitFork size={16} aria-hidden="true" />
								{expansionLabel}
							</button>
						{/if}
					</div>
				{/snippet}
				{#if detailError}
					<div class="notice" role="alert">
						{detailError}
						<button type="button" class="btn btn--ghost" onclick={() => selectNode(selectedId)}
							>{$t('workspaceGraph.retry')}</button
						>
					</div>
				{:else if !detail}
					<p role="status">{$t('workspaceGraph.detailLoading')}</p>
				{:else}
					{#if detail.attribute_items.length}
						<dl>
							{#each detail.attribute_items as attribute (attribute)}
								{@const isState =
									attribute.key === 'state' && attribute.value === detail.node.state}
								<div>
									<dt>{isState ? $t('workspaceGraph.status') : attribute.label}</dt>
									<dd>{isState ? graphStateLabel(detail.node, $t) : (attribute.value ?? '—')}</dd>
								</div>
							{/each}
						</dl>
					{/if}
					{#if finding}
						<section>
							<h3>{$t('workspaceGraph.findingSection')}</h3>
							<a
								href={resolve(
									`/workspaces/${encodeURIComponent(workspaceId)}/objectives/${encodeURIComponent(finding.finding.objective_id)}?finding_id=${encodeURIComponent(finding.finding.finding_id)}`
								)}
							>
								{$t('workspaceGraph.openFinding')}<ArrowUpRight size={15} aria-hidden="true" />
							</a>
						</section>
						{#if finding.limitations.length}
							<section>
								<h3>{$t('workspaceGraph.limitations')}</h3>
								<ul>
									{#each finding.limitations as limitation, index (index)}<li>
											{limitation}
										</li>{/each}
								</ul>
							</section>
						{/if}
					{/if}
					{#if 'source' in detail}
						<section>
							<h3>{$t('workspaceGraph.sourceSection')}</h3>
							{#if detail.source}{@render sourceRow(detail.source)}{:else}<p>
									{$t('workspaceGraph.sourceUnavailable')}
								</p>{/if}
						</section>
					{:else if 'sources' in detail && detail.sources.length}
						<section>
							<h3>{$t('workspaceGraph.sourcesSection')} ({detail.sources.length})</h3>
							{#each detail.sources as source (source)}{@render sourceRow(source)}{/each}
						</section>
					{/if}
					<section>
						<h3>{$t('workspaceGraph.relationsSection')}</h3>
						{#if previewError}<p role="alert">{previewError}</p>{/if}
						<dl>
							{#each Object.entries(detail.relation_counts) as [relation, count] (relation)}
								{@const label = $t(`workspaceGraph.relationGroups.${relation}`)}
								<div class="related">
									<dt>{label} <span>{count}</span></dt>
									<dd>
										{#each detail.relations[relation] ?? [] as neighbor (neighbor.id)}
											<button
												type="button"
												class="neighbor"
												title={neighbor.name}
												disabled={expansionLoading}
												onclick={() => follow(relation, neighbor.id)}
											>
												<span>{neighbor.name}</span><ChevronRight size={16} />
											</button>
										{/each}
										{#if count > (detail.relations[relation]?.length ?? 0)}
											<button
												type="button"
												class="clear"
												disabled={expansionLoading ||
													cursors[JSON.stringify([selectedId, 'both', relation])] === null}
												onclick={() => {
													resetExpansion();
													direction = 'both';
													edgeType = relation;
													void expand();
												}}>{$t('workspaceGraph.moreOf', { relation: label })}</button
											>
										{/if}
									</dd>
								</div>
							{/each}
						</dl>
						{#if !Object.keys(detail.relation_counts).length}<p>
								{$t('workspaceGraph.noRelations')}
							</p>{/if}
					</section>
				{/if}
				{@render actions()}
			</aside>
		</div>
	{/if}
</section>

<style>
	.graph-page {
		min-width: 0;
		font-size: 14px;
	}
	.graph-heading,
	.detail-heading,
	.toolbar,
	.search,
	.toggle,
	.notice,
	dl div,
	a {
		display: flex;
		align-items: center;
		gap: var(--space-2);
	}
	.graph-heading {
		margin-bottom: var(--space-3);
		flex-wrap: wrap;
	}
	h1,
	h2,
	h3 {
		font-weight: 650;
		line-height: 1.35;
	}
	h1 {
		font-size: 20px;
		margin-right: auto;
	}
	h2 {
		font-size: 16px;
	}
	h3 {
		font-size: 14px;
		margin-bottom: var(--space-2);
	}
	.count,
	.detail-heading span,
	dt,
	small,
	.expansion label,
	[role='status'] {
		color: var(--text-secondary);
		font-size: 13px;
	}
	.count,
	dd {
		font-variant-numeric: tabular-nums;
	}
	.graph-body {
		display: grid;
		grid-template-columns: minmax(0, 1fr) 336px;
		border: 1px solid var(--border-default);
		border-radius: 12px;
		overflow: hidden;
		background: var(--surface-card);
	}
	.canvas {
		min-width: 0;
	}
	.toolbar,
	.notice {
		padding: var(--space-3);
		flex-wrap: wrap;
	}
	.search,
	select,
	.tool {
		min-height: 36px;
		border: 1px solid var(--border-strong);
		border-radius: 8px;
		color: var(--text-primary);
		background: var(--surface-card);
		font-size: 13px;
	}
	.search {
		flex: 1 1 220px;
		min-width: 0;
		padding: 0 2px 0 10px;
		gap: 0;
		color: var(--text-secondary);
	}
	.search :global(svg) {
		flex-shrink: 0;
	}
	.match-count {
		margin-inline: 4px;
		white-space: nowrap;
		font-variant-numeric: tabular-nums;
	}
	.search button {
		display: grid;
		place-items: center;
		flex: 0 0 32px;
		height: 32px;
		border-radius: 6px;
	}
	.search input {
		width: 100%;
		min-width: 0;
		color: var(--text-primary);
		border: 0;
		padding: 0 8px;
		background: transparent;
		caret-color: var(--brand-primary);
		outline: none;
		box-shadow: none;
	}
	.search input::placeholder {
		color: var(--text-secondary);
	}
	.search:focus-within {
		border-color: var(--brand-primary);
		box-shadow: var(--focus-ring);
	}
	select {
		min-width: 0;
		max-width: 100%;
		padding: 4px 8px;
	}
	.toggle {
		font-size: 13px;
		padding-inline: 4px;
	}
	.toggle input {
		accent-color: var(--brand-primary);
		width: 16px;
		height: 16px;
	}
	.tool {
		width: 36px;
		display: grid;
		place-items: center;
	}
	.search button:hover,
	.tool:hover {
		color: var(--brand-primary);
		background: var(--brand-soft);
	}
	.graph-page :is(button, select, a):focus-visible {
		outline: 2px solid var(--brand-primary);
		outline-offset: 1px;
	}
	button:not(:disabled),
	select:not(:disabled) {
		cursor: pointer;
	}
	.notice {
		justify-content: space-between;
		background: var(--bg-subtle);
	}
	[role='alert'] {
		color: var(--danger-text);
	}
	.warning {
		color: var(--warning-text);
	}
	aside {
		border-left: 1px solid var(--border-default);
		min-width: 0;
		max-height: clamp(430px, calc(100dvh - 325px), 840px);
		padding: var(--space-4);
		overflow: auto;
		overflow-wrap: anywhere;
	}
	dl div {
		justify-content: space-between;
	}
	.detail-heading {
		gap: var(--space-1);
	}
	.detail-heading .tool {
		border: 0;
		color: var(--text-secondary);
	}
	.detail-heading .tool:disabled {
		color: var(--text-disabled);
	}
	.detail-heading span {
		margin-inline: auto var(--space-1);
		color: var(--info-text);
		font-weight: 600;
	}
	.node-title {
		margin-top: var(--space-2);
		font-size: 18px;
		line-height: 1.45;
		margin-bottom: var(--space-4);
	}
	.node-title:focus-visible {
		outline: 2px solid var(--brand-primary);
		outline-offset: 2px;
	}
	@media (prefers-reduced-motion: no-preference) {
		.node-title span {
			animation: change-title 120ms var(--ease-standard);
		}
		.branch-tools button[aria-expanded='false'] {
			animation: change-title 110ms var(--ease-standard);
		}
	}
	@keyframes change-title {
		from {
			opacity: 0.5;
		}
		to {
			opacity: 1;
		}
	}
	dl .related {
		display: block;
		padding-block: var(--space-2);
	}
	.related dt,
	.neighbor,
	summary {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--space-2);
	}
	.related dt {
		font-weight: 600;
		font-variant-numeric: tabular-nums;
	}
	.related dd {
		text-align: start;
		font-weight: 450;
	}
	.neighbor,
	summary {
		width: 100%;
		min-height: 40px;
		padding: 6px 4px;
		text-align: start;
		border-radius: 6px;
		cursor: pointer;
	}
	.neighbor :global(svg) {
		flex: none;
		color: var(--text-secondary);
	}
	.neighbor:hover,
	summary:hover {
		color: var(--info-text);
		background: var(--brand-soft);
	}
	.neighbor span {
		display: -webkit-box;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		-webkit-box-orient: vertical;
		overflow: hidden;
		overflow-wrap: anywhere;
	}
	.branch-tools {
		display: flex;
		align-items: center;
		gap: var(--space-2);
		font-variant-numeric: tabular-nums;
		margin-top: var(--space-2);
	}
	.branch-tools .clear {
		margin-right: auto;
		min-height: 36px;
	}
	.branch-tools button:disabled {
		color: var(--text-disabled);
	}
	@media (min-width: 961px) {
		.branch-tools {
			position: sticky;
			bottom: calc(-1 * var(--space-4));
			margin-inline: calc(-1 * var(--space-4));
			background: var(--bg-subtle);
			border-top: 1px solid var(--border-default);
			padding: var(--space-2) var(--space-4);
		}
		aside {
			scroll-padding-bottom: 56px;
		}
	}
	.expansion {
		border-top: 1px solid var(--border-default);
		padding-block: var(--space-2);
	}
	summary {
		justify-content: flex-start;
	}
	summary :global(svg:last-child) {
		margin-left: auto;
	}
	details[open] summary :global(svg:last-child) {
		transform: rotate(180deg);
	}
	.expansion button {
		width: 100%;
		margin-top: var(--space-2);
	}
	.choices {
		display: grid;
		grid-template-columns: minmax(0, 4fr) minmax(0, 5fr);
		gap: 10px;
		margin: var(--space-4) 0;
	}
	.expansion label {
		display: grid;
		gap: 4px;
	}
	.expansion button {
		min-height: 38px;
		padding: 7px 12px;
		font-size: 14px;
	}
	aside section,
	aside > dl {
		border-top: 1px solid var(--border-default);
		padding: var(--space-3) 0;
	}
	dl div {
		align-items: baseline;
		padding-block: 3px;
	}
	dd {
		text-align: right;
		font-weight: 550;
	}
	a,
	.clear {
		width: fit-content;
		color: var(--brand-primary);
		font-weight: 550;
		gap: 4px;
	}
	a:hover,
	.clear {
		text-decoration: underline;
	}
	ul {
		padding-left: 18px;
		list-style: disc;
	}
	.source + .source {
		margin-top: var(--space-3);
	}
	.source small {
		display: block;
	}
	blockquote {
		margin-top: 4px;
		font-size: 14px;
		white-space: pre-wrap;
	}
	@media (max-width: 960px) {
		.graph-body {
			grid-template-columns: minmax(0, 1fr);
		}
		aside {
			border-left: 0;
			border-top: 1px solid var(--border-default);
			max-height: none;
		}
	}
	@media (max-width: 640px) {
		.graph-heading h1 {
			font-size: 18px;
		}
		.toolbar {
			padding: var(--space-2);
		}
		.search {
			flex-basis: 100%;
		}
		.toolbar select {
			flex: 1 1 auto;
		}
		.toolbar .toggle {
			min-height: 36px;
		}
		.search input {
			font-size: 16px;
		}
	}
</style>
