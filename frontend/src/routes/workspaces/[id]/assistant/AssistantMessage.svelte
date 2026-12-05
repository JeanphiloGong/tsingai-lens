<script lang="ts">
	import { RotateCcw } from '@lucide/svelte';
	import IconButton from '../../../_shared/IconButton.svelte';
	import { t } from '../../../_shared/i18n';
	import type { ConversationMessage } from '$lib/conversation/api';
	import TaskTranscriptActivity from './TaskTranscriptActivity.svelte';
	import type { ChatProgress, TaskTranscriptEntry } from '$lib/agent/api';
	import type { ChatFeedbackInput, ChatFeedbackState } from '$lib/conversation/api';
	import MessageFeedback from './MessageFeedback.svelte';
	import ResearchProgress from './ResearchProgress.svelte';
	import MessageContent from './MessageContent.svelte';
	import { formatTime, type CurrentReading } from '$lib/research/conversationPresentation';
	export let message: ConversationMessage;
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
</script>

<article
	class="assistant-message"
	class:streaming={streaming || recovering}
	data-testid="assistant-message"
	data-message-id={message.message_id}
>
	<div class="assistant-mark" aria-hidden="true">AI</div>
	<div class="assistant-content">
		{#if (streaming || recovering) && progress}
			<ResearchProgress {progress} {progressHistory} {readings} />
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
				{/if}
			</div>
		{/if}
	</div>
</article>

<style>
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
	.assistant-mark {
		display: grid;
		place-items: center;
		background: var(--surface-card);
		border: 1px solid var(--brand-border);
		color: var(--brand-primary);
		font-weight: 800;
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

	.assistant-message.streaming .assistant-mark {
		border-color: var(--brand-primary);
		box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-primary) 12%, transparent);
		transition: box-shadow var(--motion-fast) var(--ease-standard);
	}

	.assistant-mark {
		width: 36px;
		height: 36px;
		border-radius: 50%;
		font-size: 10px;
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
