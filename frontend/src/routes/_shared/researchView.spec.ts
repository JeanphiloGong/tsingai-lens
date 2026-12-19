import { beforeEach, describe, expect, it, vi } from 'vitest';
import { requestJson } from './api';
import { fetchExperimentAnalysis } from './researchView';

vi.mock('./api', () => ({ requestJson: vi.fn() }));
const request = vi.mocked(requestJson);

const source = {
	document_id: 'paper',
	source_digest: 'd'.repeat(64),
	source_fingerprint: 'f'.repeat(64),
	source_kind: 'text_window',
	source_ref: 'abstract',
	quote: 'The scan strategy changes residual stress.'
};
const base = {
	workspace_id: 'lab',
	objective_id: 'question',
	analysis_version: 2,
	projection_version: 'objective-evidence.v2',
	status: 'succeeded',
	phase: 'abstained',
	disposition: 'coverage_incomplete',
	reasons: ['Methods and results are missing.'],
	coverage: [
		{
			document_id: 'paper',
			status: 'incomplete',
			reason: 'Only the first page is available.',
			experiments: [],
			screening_note: 'Missing pages',
			source_refs: [source],
			observations: [
				{
					statement: 'The scan strategy changes residual stress.',
					limitations: ['No path or value is reported.'],
					result_kind: 'reported',
					source_refs: [source]
				}
			]
		}
	],
	gaps: [],
	selections: [],
	comparison_groups: [],
	experiments: [],
	findings: []
};

describe('fixed objective evidence projections', () => {
	beforeEach(() => request.mockReset());

	it('accepts a completed abstention with source-grounded observations', async () => {
		request.mockResolvedValue(base);
		await expect(fetchExperimentAnalysis('lab', 'question', 2)).resolves.toEqual(base);
		expect(request).toHaveBeenCalledWith(
			'/workspaces/lab/objectives/question/experiment-analysis?analysis_version=2'
		);
	});

	it.each([
		{ projection_version: undefined },
		{ projection_version: 'paper-experiment-analysis.v1' },
		{ analysis_version: 3 },
		{ coverage: [] },
		{ coverage: [...base.coverage, ...base.coverage] },
		{ coverage: [{ ...base.coverage[0], source_refs: [] }] },
		{
			coverage: [
				{
					...base.coverage[0],
					observations: [{ ...base.coverage[0].observations[0], limitations: [] }]
				}
			]
		},
		{
			coverage: [
				{
					...base.coverage[0],
					observations: [
						{
							...base.coverage[0].observations[0],
							source_refs: [{ ...source, source_ref: 'unknown' }]
						}
					]
				}
			]
		}
	])('rejects inconsistent fixed records %#', async (override) => {
		request.mockResolvedValue({ ...base, ...override });
		await expect(fetchExperimentAnalysis('lab', 'question', 2)).rejects.toThrow();
	});

	it('rejects a gap outside the fully reviewed scope', async () => {
		request.mockResolvedValue({
			...base,
			disposition: 'insufficient_evidence',
			coverage: [{ ...base.coverage[0], status: 'excluded' }],
			gaps: [
				{
					gap_id: 'gap_1',
					document_ids: ['other-paper'],
					missing_evidence: 'Methods',
					why_it_matters: 'Binding',
					resolution_criteria: 'Read it'
				}
			]
		});
		await expect(fetchExperimentAnalysis('lab', 'question', 2)).rejects.toThrow(
			'Experiment analysis response does not match the requested analysis.'
		);
	});

	it('accepts a preserved legacy Objective projection', async () => {
		request.mockResolvedValue({
			workspace_id: 'lab',
			objective_id: 'question',
			analysis_version: 1,
			projection_version: 'legacy-objective-analysis.v1',
			status: 'succeeded',
			phase: 'historical',
			selections: [],
			comparison_groups: [],
			experiments: [],
			findings: [
				{
					finding_id: 'legacy-finding-1',
					statement: 'The historical result remains available.',
					factors: [],
					outcome: '',
					direction: '',
					assertion_strength: 'descriptive',
					attribution_scope: 'historical_snapshot',
					synthesis_status: 'historical',
					certainty: null,
					display_rank: 0,
					mechanisms: [],
					scientific_context: {},
					limitations: [],
					selection_ids: [],
					comparison_group_ids: [],
					origin: 'legacy_snapshot',
					parent_finding_id: null
				}
			],
			legacy_evidence: []
		});
		await expect(fetchExperimentAnalysis('lab', 'question', 1)).resolves.toMatchObject({
			projection_version: 'legacy-objective-analysis.v1',
			findings: [{ statement: 'The historical result remains available.' }]
		});
	});

	it('keeps the legacy projection contract separate', async () => {
		request.mockResolvedValue({
			...base,
			projection_version: 'paper-experiment-analysis.v1',
			status: undefined,
			phase: undefined,
			disposition: undefined,
			reasons: undefined,
			coverage: undefined,
			gaps: undefined
		});
		await expect(fetchExperimentAnalysis('lab', 'question', 2)).resolves.toMatchObject({
			projection_version: 'paper-experiment-analysis.v1',
			workspace_id: 'lab',
			objective_id: 'question',
			analysis_version: 2
		});
	});
});
