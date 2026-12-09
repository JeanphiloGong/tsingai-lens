<script lang="ts">
	import type { OperationPolicyEvidence } from '$lib/agent/api';
	import { t } from '../../../_shared/i18n';

	export let evidence: OperationPolicyEvidence;
</script>

{#if evidence.decision_basis || evidence.effective_permission_mode}
	<small>
		{#if evidence.decision_basis}{$t(`agentPolicy.basis.${evidence.decision_basis}`)}{/if}
		{#if evidence.effective_permission_mode && evidence.authorization_revision != null}
			{$t('agentPolicy.operation', {
				mode: $t(`agentPolicy.modes.${evidence.effective_permission_mode}`),
				revision: evidence.authorization_revision
			})}
		{/if}
	</small>
{/if}

<style>
	small {
		display: block;
		color: var(--text-secondary);
		font-size: 12px;
	}
</style>
