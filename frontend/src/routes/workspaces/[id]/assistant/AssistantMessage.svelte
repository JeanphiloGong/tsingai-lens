<script lang="ts">
	import { RotateCcw } from '@lucide/svelte';
	import IconButton from '../../../_shared/IconButton.svelte';
	import { t } from '../../../_shared/i18n';
	import type { ConversationMessage } from '$lib/conversation/api';
	import TaskTranscriptActivity from './TaskTranscriptActivity.svelte';
	import type { ChatProgress, TaskPolicySnapshot, TaskTranscriptEntry } from '$lib/agent/api';
	import type { ChatFeedbackInput, ChatFeedbackState } from '$lib/conversation/api';
	import MessageFeedback from './MessageFeedback.svelte';
	import ResearchProgress from './ResearchProgress.svelte';
	import MessageContent from './MessageContent.svelte';
	import { formatTime, type CurrentReading } from '$lib/research/conversationPresentation';
	import AgentAvatar from '../../../_shared/AgentAvatar.svelte';
	export let message: ConversationMessage;
	export let taskPolicy: TaskPolicySnapshot | undefined = undefined;
	export let taskId: string | undefined = undefined;
	export let entries: TaskTranscriptEntry[] = [];
	export let live = false;
	export let disabled = false;
	export let onRegenerate: (() => void) | undefined = undefined;
	export let feedbackState: ChatFeedbackState | undefined = undefined;
	export let onFeedback: (messageId: string, input: ChatFeedbackInput) => Promise<boolean>;
	export let streaming = false;
	export let recovering = false;
	export let incomplete = false;
	export let streamingText = '';
	export let progress: ChatProgress | null = null;
	export let progressHistory: ChatProgress[] = [];
	export let readings: CurrentReading[] = [];
	$: activeProgress =
		progress &&
		!['completed', 'failed', 'approval_required', 'interrupted', 'cancelled', 'terminal'].includes(
			progress.phase
		)
			? progress
			: null;
</script>

<article
	class="assistant-message"
	class:streaming={streaming || recovering}
	data-testid="assistant-message"
	data-message-id={message.message_id}
>
	<AgentAvatar active={streaming || recovering} />
	<div class="assistant-content">
		{#if taskPolicy?.permission_mode && taskPolicy.permission_revision != null}
			<p class="task-policy">
				{$t('agentPolicy.task', {
					mode: $t(`agentPolicy.modes.${taskPolicy.permission_mode}`),
					revision: taskPolicy.permission_revision
				})}
			</p>
		{/if}
		{#if (streaming || recovering) && activeProgress}
			<ResearchProgress progress={activeProgress} {progressHistory} {readings} />
		{/if}
		{#if taskId && entries.length}
			<TaskTranscriptActivity {taskId} {entries} {live} />
		{/if}
		{#if !recovering}
			<time>{formatTime(message.created_at)}</time>
			<MessageContent
				content={streaming ? streamingText : message.content}
				citations={streaming ? [] : (message.citations ?? [])}
				{streaming}
			/>
		{/if}
		{#if !streaming && !incomplete && !message.message_id.startsWith('local-') && message.content.trim() && !message.tool_calls.length}
			<div class="answer-actions">
				{#if onRegenerate}
					<IconButton
						label={$t('researchAgent.revision.regenerate')}
						{disabled}
						onClick={onRegenerate}><RotateCcw size={16} /></IconButton
					>
				{/if}
				{#if message.can_rate}
					<MessageFeedback
						messageId={message.message_id}
						state={feedbackState}
						onSave={(input) => onFeedback(message.message_id, input)}
					/>
				{:else if feedbackState?.feedback}
					<small class="task-policy">
						{$t('researchAgent.feedback.historical')}
						{$t(
							feedbackState.feedback.rating === 'helpful'
								? 'researchAgent.feedback.helpful'
								: 'researchAgent.feedback.notHelpful'
						)}
						{#if feedbackState.feedback.comment}
							· {feedbackState.feedback.comment}{/if}
					</small>
				{/if}
			</div>
		{/if}
	</div>
</article>

<style>
	.task-policy {
		margin: 0 0 4px;
		color: var(--text-secondary);
		font-size: 12px;
	}
	.answer-actions {
		display: flex;
		align-items: flex-start;
		gap: 4px;
		margin-top: 6px;
	}
	.answer-actions :global(.message-feedback) {
		margin-top: 0;
		min-width: 0;
	}
	.assistant-content > time {
		display: block;
		margin-bottom: 5px;
		color: var(--text-tertiary);
		font-size: 11px;
	}

	.assistant-message {
		display: grid;
		grid-template-columns: 36px minmax(0, 1fr);
		gap: 12px;
		margin-bottom: 18px;
		animation: message-enter var(--motion-fast) var(--ease-standard) both;
	}

	.assistant-content {
		max-width: 760px;
		min-width: 0;
	}

	@keyframes message-enter {
		from {
			opacity: 0;
			transform: translateY(6px);
		}
		to {
			opacity: 1;
			transform: translateY(0);
		}
	}
</style>
