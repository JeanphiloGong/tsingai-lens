import { page } from 'vitest/browser';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-svelte';
import { language } from '../../../_shared/i18n';
import type { ExperimentFinding } from '../../../_shared/researchView';
import FindingResults from './FindingResults.svelte';

const finding: ExperimentFinding = {
	workspace_id: 'col_123',
	objective_id: 'obj_1',
	analysis_version: 1,
	finding_id: 'finding-1',
	statement: 'Higher laser power was associated with lower porosity.',
	factors: ['laser power'],
	outcome: 'porosity',
	direction: 'decrease',
	assertion_strength: 'associative',
	attribution_scope: 'isolated_effect',
	synthesis_status: 'condition_dependent',
	certainty: 0.82,
	display_rank: 0,
	mechanisms: [
		{
			source_term: 'laser power',
			relation_type: 'associated_with',
			target_term: 'porosity',
			direction: 'decrease',
			assertion_strength: 'associative'
		}
	],
	scientific_context: {
		material: [{ name: 'alloy', value: '316L', unit: null }],
		process: [{ name: 'process', value: 'LPBF', unit: null }]
	},
	limitations: ['Scan speed differed between the compared studies.'],
	selection_ids: ['selection-1'],
	comparison_group_ids: ['group-1'],
	origin: 'system_generated',
	parent_finding_id: null
};

beforeEach(() => language.set('en'));

describe('FindingResults', () => {
	it('lists findings and reports the selected finding request', async () => {
		const selectFinding = vi.fn();
		render(FindingResults, { findings: [finding], onSelectFinding: selectFinding });

		await expect.element(page.getByRole('heading', { name: 'Research findings' })).toBeVisible();
		await expect
			.element(page.getByText('Higher laser power was associated with lower porosity.'))
			.toBeVisible();
		await page
			.getByRole('button', { name: /Higher laser power was associated with lower porosity/ })
			.click();
		expect(selectFinding).toHaveBeenCalledWith('finding-1');
	});

	it('renders selected Finding details and its source-grounded limits', async () => {
		render(FindingResults, { findings: [finding], selectedFindingId: 'finding-1' });

		await expect
			.element(
				page.getByRole('heading', {
					name: 'Higher laser power was associated with lower porosity.'
				})
			)
			.toBeVisible();
		await expect.element(page.getByText('laser power → porosity')).toBeVisible();
		await expect
			.element(page.getByText('Scan speed differed between the compared studies.'))
			.toBeVisible();
		await expect.element(page.getByText('82%')).toBeVisible();
	});
});
