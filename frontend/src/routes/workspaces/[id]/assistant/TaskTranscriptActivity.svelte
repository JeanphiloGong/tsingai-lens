<script lang="ts">
	import OperationPolicy from './OperationPolicy.svelte';
	import {
		BookOpen,
		ChevronRight,
		CircleAlert,
		ListTree,
		LoaderCircle,
		Search,
		Table2,
		Wrench
	} from '@lucide/svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/stores';
	import type { TaskTranscriptEntry } from '$lib/agent/api';
	import { withChatReturnTo } from '$lib/document/source-context';
	import { capabilityName } from '$lib/research/capabilityPresentation';
	import { taskTranscriptRows } from '$lib/research/conversationPresentation';
	import { t } from '../../../_shared/i18n';
	import MessageContent from './MessageContent.svelte';

	export let taskId: string;
	export let entries: TaskTranscriptEntry[];
	export let live: boolean;

	$: rows = taskTranscriptRows(entries);
	$: returnTo = $page.url.pathname.endsWith('/assistant')
		? `${$page.url.pathname}${$page.url.search}`
		: '';
	$: steps = rows.filter((row) => row.kind === 'tool').length;
	$: failed = rows.some(
		(row) => row.kind === 'error' || (row.kind === 'tool' && row.result?.kind === 'error')
	);
	$: phase = failed ? 'failed' : live ? 'live' : 'settled';
	let previousPhase: typeof phase | undefined;
	let open = false;
	let height: number | undefined;
	function measureSteps(node: HTMLElement) {
		let frame = 0;
		const observer = new ResizeObserver(() => {
			cancelAnimationFrame(frame);
			frame = requestAnimationFrame(() => {
				height = node.offsetHeight;
			});
		});
		observer.observe(node);
		return {
			destroy() {
				observer.disconnect();
				cancelAnimationFrame(frame);
			}
		};
	}
	let trigger: HTMLButtonElement;
	let panel: HTMLDivElement;
	$: if (phase !== previousPhase) {
		if (phase === 'settled' && panel?.contains(document.activeElement))
			trigger?.focus({ preventScroll: true });
		open = phase !== 'settled';
		previousPhase = phase;
	}

	const icons: Record<string, typeof Wrench> = {
		read_source: BookOpen,
		search_sources: Search,
		inspect_table: Table2,
		inspect_document_sources: ListTree
	};
	function toolIcon(name: string | null) {
		return icons[name ?? ''] ?? Wrench;
	}
</script>

{#if rows.length}
	<div class="process" data-testid={`task-transcript-${taskId}`}>
		<button
			type="button"
			class="fold"
			bind:this={trigger}
			aria-expanded={open}
			aria-controls={`process-${taskId}`}
			on:click={() => (open = !open)}
		>
			<span class="chevron" class:expanded={open}
				><ChevronRight size={13} aria-hidden="true" /></span
			>
			{steps
				? $t(
						steps === 1 ? 'researchAgent.capability.stepOne' : 'researchAgent.capability.stepMany',
						{ count: steps }
					)
				: $t('researchAgent.capability.activity')}
			{#if failed}<span class="failure">{$t('researchAgent.capability.statusFailed')}</span>{/if}
		</button>
		<div
			class="panel"
			bind:this={panel}
			id={`process-${taskId}`}
			inert={!open}
			style:height={open ? (height === undefined ? 'auto' : `${height}px`) : '0px'}
		>
			<div class="steps" use:measureSteps>
				{#each rows as row (row.id)}
					{#if row.kind === 'narration'}
						<p class="note">{row.text}</p>
					{:else if row.kind === 'error'}
						<p class="line failure">
							<CircleAlert size={14} aria-hidden="true" />{row.text ||
								$t('researchAgent.capability.statusFailed')}
						</p>
					{:else}
						{@const result = row.result}
						{@const busy = live && !result}
						{@const error = result?.kind === 'error'}
						{@const label = capabilityName(row.name, $t)}
						{@const Icon = error ? CircleAlert : busy ? LoaderCircle : toolIcon(row.name)}
						{@const details =
							result && (result.safe_output || result.artifacts?.length || result.output_truncated)}
						{#snippet line()}
							<span class="line" class:busy class:failure={error} aria-busy={busy}>
								<span class="tool-icon"><Icon size={14} aria-hidden="true" /></span>
								<span class="tool-name">{label}</span>
								<span class="context"
									>{error
										? $t('researchAgent.capability.statusFailed')
										: result?.summary ||
											$t(
												result
													? 'researchAgent.capability.statusSucceeded'
													: busy
														? 'researchAgent.capability.statusQueued'
														: 'researchAgent.capability.statusPending'
											)}</span
								>
								{#if details}<ChevronRight size={12} class="detail-arrow" aria-hidden="true" />{/if}
							</span>
						{/snippet}
						{#if result && details}
							<details>
								<summary>{@render line()}</summary>
								<div class="result">
									{#each result.artifacts ?? [] as artifact (artifact.artifact_id)}
										<div class="resource">
											{#snippet resource()}
												{#if artifact.image_url}<img
														src={artifact.image_url}
														alt={artifact.alt ?? artifact.title}
														loading="lazy"
													/>{/if}
												{artifact.title}
											{/snippet}
											{#if artifact.href}<a
													href={resolve(
														withChatReturnTo(artifact.href, returnTo) as `/workspaces/${string}`
													)}>{@render resource()}</a
												>{:else}{@render resource()}{/if}
											{#if artifact.page != null}<small
													>{$t('researchAgent.resource.page', {
														page: String(artifact.page)
													})}</small
												>{/if}
										</div>
									{/each}
									{#if result.safe_output}
										{#if !error && (row.name === 'inspect_table' || result.artifacts?.some((a) => a.kind === 'table'))}
											<MessageContent content={result.safe_output} />
										{:else}
											<blockquote>{result.safe_output}</blockquote>
										{/if}
									{/if}
									{#if result.output_truncated}<small
											>{$t('researchAgent.capability.excerptTruncated')}</small
										>{/if}
								</div>
							</details>
						{:else}
							{@render line()}
						{/if}
						<OperationPolicy evidence={row.evidence} />
					{/if}
				{/each}
			</div>
		</div>
	</div>
{/if}

<style>
	.process {
		margin-block: 2px var(--space-2);
		color: var(--text-secondary);
		font-size: 13px;
	}
	.fold,
	summary {
		cursor: pointer;
		border-radius: 4px;
	}
	.fold {
		display: inline-flex;
		align-items: center;
		gap: var(--space-1);
		min-height: 26px;
		background: transparent;
		border: 0;
		padding: 0 2px;
		color: inherit;
		font: inherit;
	}
	.fold:hover,
	summary:hover {
		color: var(--text-primary);
	}
	.fold:focus-visible,
	summary:focus-visible {
		outline: 2px solid var(--brand-primary);
		outline-offset: 1px;
	}
	.chevron,
	.tool-icon {
		display: inline-flex;
		flex: none;
	}
	.chevron,
	summary :global(.detail-arrow) {
		transition: transform var(--motion-fast) var(--ease-standard);
	}
	.chevron.expanded,
	details[open] > summary :global(.detail-arrow) {
		transform: rotate(90deg);
	}
	.panel {
		overflow: clip;
		transition: height var(--motion-normal) var(--ease-standard);
	}
	.steps {
		margin-inline-start: 8px;
		padding: 2px 3px 3px var(--space-3);
		border-inline-start: 1px solid var(--border-default);
	}
	.note,
	blockquote {
		margin: 0;
		padding-block: 3px;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	.line {
		display: flex;
		gap: 6px;
		align-items: center;
		min-height: 26px;
		margin: 0;
	}
	summary {
		list-style: none;
	}
	summary::-webkit-details-marker {
		display: none;
	}
	.context {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		min-width: 0;
	}
	.tool-name {
		font-weight: 500;
	}
	.line :global(svg) {
		flex: none;
	}
	.busy {
		color: var(--info-text);
	}
	.failure {
		color: var(--danger-text);
	}
	.result {
		margin: 2px 0 var(--space-2) 20px;
		overflow-wrap: anywhere;
	}
	.result a {
		color: var(--brand-primary);
		text-decoration: underline;
	}
	.resource {
		margin-block: var(--space-1);
	}
	.resource img {
		display: block;
		max-width: min(100%, 240px);
		max-height: 144px;
		object-fit: contain;
	}
	.resource small {
		margin-inline-start: var(--space-2);
	}
	@media (prefers-reduced-motion: no-preference) {
		.busy .tool-icon {
			animation: spin 1s linear infinite;
		}
		.busy .tool-name {
			background-image: linear-gradient(
				100deg,
				var(--info-text) 38%,
				var(--text-primary) 50%,
				var(--info-text) 62%
			);
			background-size: 240% 100%;
			background-clip: text;
			color: transparent;
			animation: glimmer 2s ease-in-out infinite;
		}
	}
	@keyframes spin {
		to {
			transform: rotate(1turn);
		}
	}
	@keyframes glimmer {
		from {
			background-position: 100% 0;
		}
		to {
			background-position: 0 0;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.panel,
		.chevron,
		summary :global(.detail-arrow) {
			transition: none;
		}
	}
</style>
