<script lang="ts">
	import { onMount, tick } from 'svelte';
	import {
		fetchAgentPermissionPolicy,
		updateAgentPermissionPolicy,
		type AgentPermissionMode,
		type AgentPermissionPolicy
	} from '$lib/workspace/workspaces';
	import { errorMessage, getApiErrorReason, isApiErrorCode } from '../../_shared/api';
	import { t } from '../../_shared/i18n';

	export let workspaceId: string;
	const modes: AgentPermissionMode[] = ['auto', 'confirm', 'read_only'];
	const controller = new AbortController();
	let policy: AgentPermissionPolicy | null = null;
	let selected: AgentPermissionMode;
	let select: HTMLSelectElement;
	let busy = true;
	let saved = false;
	let conflict = false;
	let error = '';
	let forbidden = false;

	onMount(() => {
		void load();
		return () => controller.abort();
	});

	function showError(cause: unknown) {
		forbidden = isApiErrorCode(cause, 200203) || getApiErrorReason(cause) === 'workspace_not_found';
		error = errorMessage(cause);
	}

	async function load() {
		busy = true;
		policy = null;
		error = '';
		forbidden = false;
		try {
			policy = await fetchAgentPermissionPolicy(workspaceId, controller.signal);
			selected = policy.mode;
		} catch (cause) {
			if (!controller.signal.aborted) showError(cause);
		} finally {
			busy = false;
		}
	}

	async function save() {
		if (!policy || busy || selected === policy.mode) return;
		busy = true;
		error = '';
		saved = false;
		conflict = false;
		try {
			policy = await updateAgentPermissionPolicy(
				workspaceId,
				selected,
				policy.revision,
				controller.signal
			);
			selected = policy.mode;
			saved = true;
		} catch (cause) {
			if (controller.signal.aborted) return;
			if (getApiErrorReason(cause) === 'workspace_permission_policy_conflict') {
				conflict = true;
				await load();
			} else {
				showError(cause);
			}
		} finally {
			busy = false;
		}
		await tick();
		if (!controller.signal.aborted && !forbidden) select?.focus();
	}
</script>

<section class="policy" aria-labelledby="agent-permission-title">
	<h3 id="agent-permission-title">{$t('agentPolicy.title')}</h3>
	<p>{$t('agentPolicy.appliesTo')}</p>
	{#if forbidden}
		<p role="alert">{$t('agentPolicy.unavailable')}</p>
	{:else}
		{#if policy}
			<form on:submit|preventDefault={save}>
				<label for="agent-permission-mode">{$t('agentPolicy.defaultMode')}</label>
				<select
					id="agent-permission-mode"
					bind:this={select}
					bind:value={selected}
					on:change={() => {
						saved = false;
						conflict = false;
					}}
					disabled={busy}
				>
					{#each modes as mode (mode)}<option value={mode}>{$t(`agentPolicy.modes.${mode}`)}</option
						>{/each}
				</select>
				<button
					class="btn btn--ghost btn--small"
					type="submit"
					disabled={busy || selected === policy.mode}
				>
					{$t(busy ? 'agentPolicy.saving' : 'agentPolicy.save')}
				</button>
			</form>
			<p role="status">
				{$t(saved ? 'agentPolicy.saved' : 'agentPolicy.current', {
					mode: $t(`agentPolicy.modes.${policy.mode}`),
					revision: policy.revision
				})}
			</p>
		{:else if busy}
			<p role="status">{$t('agentPolicy.loading')}</p>
		{/if}
		{#if conflict}<p role="alert">{$t('agentPolicy.conflict')}</p>{/if}
		{#if error}
			<p role="alert">{error}</p>
			{#if !policy}<button type="button" class="btn btn--ghost btn--small" on:click={load}
					>{$t('admin.retry')}</button
				>{/if}
		{/if}
	{/if}
</section>

<style>
	.policy {
		padding: 18px 20px;
		border: 1px solid var(--border-default);
		border-radius: 8px;
		background: var(--surface-card);
	}
	h3 {
		margin: 0;
		font-size: 1rem;
	}
	p {
		margin: 6px 0 0;
		color: var(--text-secondary);
		font-size: 0.875rem;
	}
	form {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 8px;
		margin-block: 12px;
	}
	select {
		max-width: 100%;
		padding: 6px;
		font: inherit;
		color: var(--text-primary);
		background: var(--surface-card);
		border: 1px solid var(--border-default);
		border-radius: 4px;
	}
	[role='alert'] {
		color: var(--danger-text);
	}
</style>
