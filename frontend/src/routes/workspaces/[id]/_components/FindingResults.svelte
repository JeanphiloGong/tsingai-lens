<script lang="ts">
	import { t } from '../../../_shared/i18n';
	import type { ExperimentFinding } from '../../../_shared/researchView';

	export let findings: ExperimentFinding[] = [];
	export let selectedFindingId = '';
	export let onSelectFinding: (findingId: string) => void = () => undefined;

	$: orderedFindings = [...findings].sort((left, right) => left.display_rank - right.display_rank);
	$: selectedFinding =
		orderedFindings.find((item) => item.finding_id === selectedFindingId) ?? null;

	function text(value: unknown) {
		return value === null || value === undefined ? '' : String(value).trim();
	}

	function statusLabel(status: string) {
		switch (status) {
			case 'agreement':
				return $t('objectiveWorkspace.agreement');
			case 'conflict':
				return $t('objectiveWorkspace.conflict');
			case 'condition_dependent':
				return $t('objectiveWorkspace.condition_dependent');
			case 'insufficient_confirmation':
				return $t('objectiveWorkspace.insufficient_confirmation');
			default:
				return status || $t('objectiveWorkspace.notReported');
		}
	}

	function attributeValue(attribute: { value: unknown; unit: string | null }) {
		return [text(attribute.value), text(attribute.unit)].filter(Boolean).join(' ');
	}

	function contextItems(finding: ExperimentFinding) {
		return Object.entries(finding.scientific_context ?? {}).flatMap(([scope, values]) =>
			values.map((attribute) => ({
				scope,
				text: `${attribute.name}: ${attributeValue(attribute)}`
			}))
		);
	}
</script>

<section class="finding-results" aria-labelledby="finding-results-title">
	<header class="finding-results__header">
		<div>
			<p class="eyebrow">{$t('objectiveWorkspace.scientificJudgment')}</p>
			<h2 id="finding-results-title">{$t('objectiveWorkspace.findings')}</h2>
		</div>
		<span class="count">{$t('objectiveWorkspace.findingCount', { count: findings.length })}</span>
	</header>

	{#if !orderedFindings.length}
		<p class="empty">{$t('objectiveWorkspace.emptyFindings')}</p>
	{:else}
		<div class="finding-layout">
			<nav class="finding-list" aria-label={$t('objectiveWorkspace.findings')}>
				{#each orderedFindings as finding (finding.finding_id)}
					<button
						class="finding-card"
						class:selected={finding.finding_id === selectedFindingId}
						type="button"
						aria-pressed={finding.finding_id === selectedFindingId}
						on:click={() => onSelectFinding(finding.finding_id)}
					>
						<span class="finding-card__status">{statusLabel(finding.synthesis_status)}</span>
						<strong>{finding.statement}</strong>
						<span class="finding-card__meta">
							{finding.outcome || $t('objectiveWorkspace.notReported')}
							{#if finding.direction}
								· {finding.direction}{/if}
						</span>
					</button>
				{/each}
			</nav>

			{#if selectedFinding}
				<article class="finding-detail" aria-labelledby={`finding-${selectedFinding.finding_id}`}>
					<header>
						<div>
							<p class="eyebrow">{statusLabel(selectedFinding.synthesis_status)}</p>
							<h3 id={`finding-${selectedFinding.finding_id}`}>{selectedFinding.statement}</h3>
						</div>
						{#if selectedFinding.certainty !== null}
							<span class="certainty">{Math.round(selectedFinding.certainty * 100)}%</span>
						{/if}
					</header>

					<dl class="finding-facts">
						<div>
							<dt>{$t('objectiveWorkspace.outcome')}</dt>
							<dd>{selectedFinding.outcome || $t('objectiveWorkspace.notReported')}</dd>
						</div>
						<div>
							<dt>{$t('objectiveWorkspace.direction')}</dt>
							<dd>{selectedFinding.direction || $t('objectiveWorkspace.notReported')}</dd>
						</div>
						<div>
							<dt>{$t('objectiveWorkspace.assertionStrength')}</dt>
							<dd>{selectedFinding.assertion_strength || $t('objectiveWorkspace.notReported')}</dd>
						</div>
						<div>
							<dt>{$t('objectiveWorkspace.attributionScope')}</dt>
							<dd>{selectedFinding.attribution_scope || $t('objectiveWorkspace.notReported')}</dd>
						</div>
					</dl>

					{#if selectedFinding.factors.length}
						<section class="finding-section">
							<h4>{$t('objectiveWorkspace.variables')}</h4>
							<div class="chips">
								{#each selectedFinding.factors as factor (factor)}<span>{factor}</span>{/each}
							</div>
						</section>
					{/if}

					{#if contextItems(selectedFinding).length}
						<section class="finding-section">
							<h4>{$t('objectiveWorkspace.scientificContext')}</h4>
							<ul>
								{#each contextItems(selectedFinding) as item (`${item.scope}-${item.text}`)}<li>
										<span>{item.scope}</span>{item.text}
									</li>{/each}
							</ul>
						</section>
					{/if}

					{#if selectedFinding.mechanisms.length}
						<section class="finding-section">
							<h4>{$t('objectiveWorkspace.mechanismRelations')}</h4>
							<ul>
								{#each selectedFinding.mechanisms as mechanism (`${mechanism.source_term}-${mechanism.target_term}`)}<li
									>
										{mechanism.source_term} → {mechanism.target_term}<small
											>{mechanism.relation_type}</small
										>
									</li>{/each}
							</ul>
						</section>
					{/if}

					{#if selectedFinding.limitations.length}
						<section class="finding-section finding-section--limits">
							<h4>{$t('objectiveWorkspace.limits')}</h4>
							<ul>
								{#each selectedFinding.limitations as limitation (limitation)}<li>
										{limitation}
									</li>{/each}
							</ul>
						</section>
					{/if}
				</article>
			{:else}
				<p class="finding-placeholder">{$t('objectiveWorkspace.selectFinding')}</p>
			{/if}
		</div>
	{/if}
</section>

<style>
	.finding-results {
		display: grid;
		gap: 16px;
		padding: 20px;
		border: 1px solid var(--border-default);
		border-radius: 12px;
		background: var(--surface-card);
	}
	.finding-results__header,
	.finding-detail > header {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 16px;
	}
	.eyebrow {
		margin: 0 0 4px;
		color: var(--brand-primary);
		font-size: 11px;
		font-weight: 700;
		letter-spacing: 0.08em;
		text-transform: uppercase;
	}
	h2,
	h3,
	h4,
	p {
		margin: 0;
	}
	h2 {
		font-size: 19px;
	}
	h3 {
		max-width: 720px;
		font-size: 18px;
		line-height: 1.4;
	}
	h4 {
		font-size: 12px;
		color: var(--text-secondary);
		text-transform: uppercase;
		letter-spacing: 0.05em;
	}
	.count,
	.finding-card__meta,
	.finding-detail small {
		color: var(--text-secondary);
		font-size: 12px;
	}
	.finding-layout {
		display: grid;
		grid-template-columns: minmax(240px, 0.8fr) minmax(0, 1.5fr);
		gap: 16px;
		align-items: start;
	}
	.finding-list {
		display: grid;
		gap: 8px;
	}
	.finding-card {
		display: grid;
		gap: 7px;
		width: 100%;
		padding: 14px;
		border: 1px solid var(--border-default);
		border-radius: 8px;
		background: var(--surface-card);
		color: var(--text-primary);
		text-align: left;
		cursor: pointer;
	}
	.finding-card:hover,
	.finding-card:focus-visible,
	.finding-card.selected {
		border-color: var(--brand-primary);
		outline: none;
	}
	.finding-card.selected {
		box-shadow: inset 3px 0 var(--brand-primary);
	}
	.finding-card__status {
		color: var(--brand-primary);
		font-size: 11px;
		font-weight: 700;
	}
	.finding-card strong {
		font-size: 14px;
		line-height: 1.45;
	}
	.finding-detail {
		display: grid;
		gap: 18px;
		padding: 18px;
		border: 1px solid var(--border-default);
		border-radius: 8px;
		background: var(--bg-subtle);
	}
	.certainty {
		padding: 5px 8px;
		border: 1px solid var(--success-border);
		border-radius: 999px;
		color: var(--success-text);
		font-size: 12px;
		font-weight: 700;
		white-space: nowrap;
	}
	.finding-facts {
		display: grid;
		grid-template-columns: repeat(4, minmax(0, 1fr));
		gap: 10px;
		margin: 0;
	}
	.finding-facts div {
		min-width: 0;
		padding: 10px;
		border: 1px solid var(--border-default);
		border-radius: 6px;
		background: var(--surface-card);
	}
	dt {
		color: var(--text-secondary);
		font-size: 11px;
	}
	dd {
		margin: 4px 0 0;
		font-size: 13px;
		word-break: break-word;
	}
	.finding-section {
		display: grid;
		gap: 8px;
	}
	.finding-section ul {
		display: grid;
		gap: 7px;
		margin: 0;
		padding-left: 18px;
		font-size: 13px;
		line-height: 1.45;
	}
	.finding-section li span {
		margin-right: 6px;
		color: var(--text-secondary);
		font-size: 11px;
		text-transform: uppercase;
	}
	.finding-section li small {
		display: block;
	}
	.chips {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
	.chips span {
		padding: 5px 8px;
		border: 1px solid var(--border-default);
		border-radius: 999px;
		background: var(--surface-card);
		font-size: 12px;
	}
	.empty,
	.finding-placeholder {
		padding: 24px 0;
		color: var(--text-secondary);
	}
	@media (max-width: 800px) {
		.finding-layout {
			grid-template-columns: 1fr;
		}
		.finding-facts {
			grid-template-columns: repeat(2, minmax(0, 1fr));
		}
	}
	@media (max-width: 480px) {
		.finding-results {
			padding: 14px;
		}
		.finding-facts {
			grid-template-columns: 1fr;
		}
	}
</style>
