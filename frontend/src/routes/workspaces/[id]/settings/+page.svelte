<script lang="ts">
	import { page } from '$app/stores';
	import { workspaces } from '$lib/workspace/workspaces';
	import { t } from '../../../_shared/i18n';
	import AgentPermissionSettings from '../AgentPermissionSettings.svelte';

	$: workspaceId = $page.params.id ?? '';
	$: workspace = $workspaces.find((item) => item.workspace_id === workspaceId);
</script>

<svelte:head>
	<title>{$t('workspace.settings.title')}</title>
</svelte:head>

<section class="settings-page" aria-labelledby="workspace-settings-title">
	<header class="settings-heading">
		<p class="settings-eyebrow">{workspace?.name || $t('workspace.unknownName')}</p>
		<h2 id="workspace-settings-title">{$t('workspace.settings.title')}</h2>
		<p>{$t('workspace.settings.description')}</p>
	</header>

	<div class="settings-section">
		<div class="settings-section-heading">
			<h3>{$t('workspace.settings.agentTitle')}</h3>
			<p>{$t('workspace.settings.agentDescription')}</p>
		</div>
		{#if workspaceId}
			{#key workspaceId}<AgentPermissionSettings {workspaceId} />{/key}
		{/if}
	</div>
</section>

<style>
	.settings-page {
		display: grid;
		gap: 24px;
		width: min(860px, 100%);
		margin: 0 auto;
	}
	.settings-heading {
		display: grid;
		gap: 8px;
		padding-bottom: 20px;
		border-bottom: 1px solid var(--border-default);
	}
	.settings-heading h2 {
		margin: 0;
		font-size: clamp(26px, 4vw, 36px);
		letter-spacing: -0.03em;
	}
	.settings-heading p:last-child,
	.settings-section-heading p {
		margin: 0;
		color: var(--text-secondary);
	}
	.settings-eyebrow {
		margin: 0;
		color: var(--text-secondary);
		font-size: 0.8rem;
		font-weight: 600;
	}
	.settings-section {
		display: grid;
		gap: 14px;
	}
	.settings-section-heading {
		display: grid;
		gap: 4px;
	}
	.settings-section-heading h3 {
		margin: 0;
		font-size: 1rem;
	}
	.settings-section :global(.policy) {
		padding: 20px;
		border-radius: var(--radius-lg);
		box-shadow: var(--shadow-xs);
	}
</style>
