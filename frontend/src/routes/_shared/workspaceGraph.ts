import { requestJson } from './api';

export type GraphNode = {
	id: string;
	kind: string;
	name: string;
	state: string | null;
};

export function graphStateLabel({ kind, state }: GraphNode, t: (key: string) => string) {
	if (!state) return '';
	if (state.startsWith('source_')) return t(`workspaceGraph.sourceStates.${state}`);
	if (kind === 'objective' && ['candidate', 'confirmed'].includes(state))
		return t(`research.objectives.${state}`);
	if (kind === 'document' && ['ready', 'processing', 'failed'].includes(state))
		return t(`research.state.${state}`);
	if (kind === 'finding' && state === 'published') return t('workspaceGraph.published');
	return state.replaceAll('_', ' ');
}

export type GraphEdge = {
	id: string;
	source: string;
	target: string;
	kind: string;
};

export type GraphPage = {
	root_node_id: string;
	nodes: GraphNode[];
	edges: GraphEdge[];
	next_cursor: string | null;
	truncated: boolean;
};

export type GraphAttribute = {
	key: string;
	label: string;
	value: string | number | boolean | null;
};

export type SourceLink = {
	node_id: string;
	document_id: string;
	source_kind: string;
	source_ref: string;
	source_version: string;
	name: string;
	page: number | null;
	unavailable_reason: string | null;
};

export type SourceCitation = SourceLink & {
	quote: string;
};

export type FindingLocation = {
	objective_id: string;
	finding_id: string;
};

export type GraphDetailBase = {
	node: GraphNode;
	attribute_items: GraphAttribute[];
	relation_counts: Record<string, number>;
	relations: Record<string, GraphNode[]>;
};

export type SourceNodeDetail = GraphDetailBase & {
	source: SourceLink | null;
};

export type EvidenceNodeDetail = GraphDetailBase & {
	sources: SourceCitation[];
};

export type FindingNodeDetail = EvidenceNodeDetail & {
	finding: FindingLocation;
	limitations: string[];
	evidence_edge_ids: string[];
};

export type GraphDetail =
	| GraphDetailBase
	| SourceNodeDetail
	| EvidenceNodeDetail
	| FindingNodeDetail;

export type NeighborDirection = 'in' | 'out' | 'both';

function graphPath(workspaceId: string) {
	return `/workspaces/${encodeURIComponent(workspaceId)}/graph`;
}

function withQuery(path: string, params: Record<string, string | number | undefined>) {
	const query = new URLSearchParams();
	for (const [key, value] of Object.entries(params)) {
		if (value !== undefined && value !== '') query.set(key, String(value));
	}
	const encoded = query.toString();
	return encoded ? `${path}?${encoded}` : path;
}

export async function readGraph(
	workspaceId: string,
	signal: AbortSignal,
	params: {
		root_node_id?: string;
		depth?: number;
		node_types?: string;
		edge_types?: string;
		limit?: number;
	} = {}
): Promise<GraphPage> {
	return (await requestJson(withQuery(graphPath(workspaceId), params), { signal })) as GraphPage;
}

export async function readNeighbors(
	workspaceId: string,
	nodeId: string,
	signal: AbortSignal,
	params: {
		direction?: NeighborDirection;
		node_types?: string;
		edge_types?: string;
		limit?: number;
		cursor?: string;
	} = {}
): Promise<GraphPage> {
	return (await requestJson(
		withQuery(`${graphPath(workspaceId)}/nodes/${encodeURIComponent(nodeId)}/neighbors`, params),
		{ signal }
	)) as GraphPage;
}

export async function readNodeDetail(
	workspaceId: string,
	nodeId: string,
	signal: AbortSignal
): Promise<GraphDetail> {
	return (await requestJson(`${graphPath(workspaceId)}/nodes/${encodeURIComponent(nodeId)}`, {
		signal
	})) as GraphDetail;
}
