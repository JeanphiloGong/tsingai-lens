<script lang="ts">
	import { onMount, tick } from 'svelte';
	import { SvelteMap, SvelteSet } from 'svelte/reactivity';
	import IconButton from '../../../_shared/IconButton.svelte';
	import Button from '../../../_shared/Button.svelte';
	import { t } from '../../../_shared/i18n';
	import {
		buildChatPresentation,
		getRecoveredChatProgress,
		getCurrentReadings,
		getTurnNotice,
		operationsFromTranscript,
		transcriptStatus
	} from '$lib/research/conversationPresentation';
	import { ArrowRight, RotateCw } from '@lucide/svelte';
	import type {
		Operation,
		ChatProgress,
		AgentTurn,
		TaskSnapshot,
		TaskExecutionEvent,
		TaskTranscriptEntry,
		TaskMessageLink
	} from '$lib/agent/api';
	import type {
		ConversationMessage,
		ChatFeedbackInput,
		ChatFeedbackState,
		ChatBranchOptions
	} from '$lib/conversation/api';
	import UserMessage from './UserMessage.svelte';
	import AssistantMessage from './AssistantMessage.svelte';
	import ResearchProgress from './ResearchProgress.svelte';
	import ResearchActivity from './ResearchActivity.svelte';
	import LiveActivityRow from './LiveActivityRow.svelte';
	import ApprovalPanel from './ApprovalPanel.svelte';
	type TimelineItem =
		| ReturnType<typeof buildChatPresentation>[number]
		| {
				kind: 'live_activity';
				id: string;
				operation: TaskExecutionEvent;
		  }
		| {
				kind: 'task_transcript';
				id: string;
				task: TaskMessageLink;
		  };
	export let messages: ConversationMessage[] = [];
	export let tasks: TaskMessageLink[] = [];
	export let transcriptsByTask = new Map<string, TaskTranscriptEntry[]>();
	export let liveTaskId: string | null = null;
	export let onOpenTranscript: (taskId: string) => void = () => {};
	$: readings = getCurrentReadings(messages);
	export let branches: ChatBranchOptions[] = [];
	export let revisionDisabled = false;
	export let onFork: (message: ConversationMessage) => void = () => {};
	export let onRevise: (
		message: ConversationMessage,
		content?: string
	) => Promise<boolean> = async () => false;
	export let onSwitchVersion: (sessionId: string) => void = () => {};
	export let running = false;
	$: actionsDisabled =
		revisionDisabled ||
		loading ||
		sending ||
		deciding ||
		running ||
		Boolean(pendingApproval) ||
		Boolean(recoveringCallId || recoveryError);
	$: questionsByAnswer = (() => {
		let question: ConversationMessage | undefined;
		const questions = new SvelteMap<string, ConversationMessage>();
		for (const message of messages) {
			if (message.role === 'user') question = message;
			else if (message.role === 'assistant' && question)
				questions.set(message.message_id, question);
		}
		return questions;
	})();
	$: unansweredQuestions = (() => {
		const ids = new SvelteSet<string>();
		let questionId = '';
		for (const message of messages) {
			if (message.role === 'user') {
				questionId = message.message_id;
				ids.add(questionId);
			} else if (
				message.role === 'assistant' &&
				message.content.trim() &&
				!message.tool_calls.length
			) {
				ids.delete(questionId);
			}
		}
		return ids;
	})();
	export let feedbackByMessage: Record<string, ChatFeedbackState> = {};
	export let onFeedback: (messageId: string, input: ChatFeedbackInput) => Promise<boolean>;
	export let sessionId = '';
	export let streamingText = '';
	export let responseSnapshot: TaskSnapshot | null = null;
	export let pendingApproval: Operation | null = null;
	export let workspaceId = '';
	export let progress: ChatProgress | null = null;
	export let progressHistory: ChatProgress[] = [];
	export let liveOperations: TaskExecutionEvent[] = [];
	export let settledTurn: AgentTurn | null = null;
	$: currentTurn = responseSnapshot ?? settledTurn;
	$: turnNotice = getTurnNotice(currentTurn);
	$: executionPlan =
		currentTurn && currentTurn.status !== 'running'
			? 'progress' in currentTurn
				? currentTurn.progress.execution_plan
				: currentTurn.execution_plan
			: null;
	export let requestError = '';
	export let approvalError = '';
	export let loadError = '';
	export let onRetrySession: () => void = () => {};
	export let onContinue: (() => void) | undefined = undefined;
	export let loading = false;
	export let sending = false;
	export let deciding = false;
	export let recoveringCallId: string | null = null;
	export let recoveryLoading = false;
	export let recoveryError = '';
	export let onRefreshRecovery: () => void = () => {};
	let now = Date.now();
	$: recovering =
		!loading &&
		!sending &&
		!pendingApproval &&
		!turnNotice &&
		(Boolean(recoveryError) || (!running && Boolean(recoveringCallId)));
	$: recoveredProgress = {
		...getRecoveredChatProgress(messages, now),
		...(responseSnapshot?.status === 'running'
			? {
					...responseSnapshot.progress,
					// The server's monotonic elapsed time is authoritative. Rebuilding it
					// from the browser wall clock makes stale or skewed timestamps look active.
					elapsed_ms: responseSnapshot.progress.elapsed_ms ?? 0
				}
			: {})
	};
	$: responseMessage =
		responseSnapshot?.message_id &&
		!messages.some((message) => message.message_id === responseSnapshot?.message_id)
			? {
					message_id: responseSnapshot.message_id,
					conversation_id: sessionId,
					role: 'assistant' as const,
					content: responseSnapshot.content,
					created_at: responseSnapshot.message_created_at ?? responseSnapshot.started_at,
					tool_call_id: null,
					tool_calls: [],
					tool_result: null,
					source_contexts: []
				}
			: null;
	$: showRecoveryRow =
		recovering &&
		!responseMessage &&
		!messages.some((message) => message.message_id.startsWith('local-stream-')) &&
		(!responseSnapshot ||
			responseSnapshot.status === 'running' ||
			responseSnapshot.status === 'accepted');
	$: showReadingRow =
		(sending || (running && !recovering && !pendingApproval && !loading)) &&
		!responseMessage &&
		!messages.some((message) => message.message_id.startsWith('local-stream-'));
	$: recoveryMessage = {
		message_id: `local-recovery-${sessionId}`,
		conversation_id: sessionId,
		role: 'assistant' as const,
		content: '',
		created_at: '',
		tool_call_id: null,
		tool_calls: [],
		tool_result: null,
		source_contexts: []
	};
	export let ready = false;
	export let onSend: (text: string) => void;
	export let decide: (decision: 'approved' | 'rejected') => void;
	const suggestionKeys = [
		'researchAgent.suggestions.greeting',
		'researchAgent.suggestions.overview',
		'researchAgent.suggestions.objectives'
	];
	$: conversationItems = buildChatPresentation(
		responseMessage ? [...messages, responseMessage] : messages,
		pendingApproval?.tool_call_id ?? null
	);
	let timelineItems: TimelineItem[] = [];
	$: timelineItems = (() => {
		const visibleMessageIds = new Set(
			conversationItems.flatMap((item) =>
				item.kind === 'message' ? [item.message.message_id] : []
			)
		);
		const byQuestion = new Map<string, TaskMessageLink[]>();
		for (const task of tasks) {
			if (!task.trigger_message_id || !visibleMessageIds.has(task.trigger_message_id)) continue;
			if (task.final_message_id && !visibleMessageIds.has(task.final_message_id)) continue;
			const related = byQuestion.get(task.trigger_message_id) ?? [];
			related.push(task);
			byQuestion.set(task.trigger_message_id, related);
		}
		const items: TimelineItem[] = [];
		for (const item of conversationItems) {
			items.push(item);
			if (item.kind !== 'message' || item.message.role !== 'user') continue;
			for (const task of byQuestion.get(item.message.message_id) ?? []) {
				items.push({ kind: 'task_transcript', id: `activity-${task.task_id}`, task });
			}
		}
		const operation = liveOperations.at(-1);
		if (
			!operation ||
			liveTaskId !== operation.task_id ||
			items.some(
				(item) => item.kind === 'task_transcript' && item.task.task_id === operation.task_id
			)
		)
			return items;
		const index = conversationItems.findLastIndex(
			(item) => item.kind === 'message' && item.message.role === 'user'
		);
		const live = { kind: 'live_activity' as const, id: 'live-' + operation.task_id, operation };
		return index < 0
			? [live, ...items]
			: [...items.slice(0, index + 1), live, ...items.slice(index + 1)];
	})();
	let scrollElement: HTMLDivElement;
	let contentElement: HTMLDivElement;
	let following = true;
	let visibleCount = 20;
	let loadingEarlier = false;
	let scrollFrame = 0;
	let observedSessionId = '';
	let wasSending = false;
	let previousItemCount = 0;
	let mounted = false;
	let visibleItems: TimelineItem[] = [];
	$: followNewTurn(sending);
	$: {
		resetSession(sessionId);
		preserveReadingWindow(timelineItems.length);
		visibleItems = timelineItems.slice(-visibleCount);
	}

	function preserveReadingWindow(count: number) {
		if (!following) visibleCount = Math.max(20, visibleCount + count - previousItemCount);
		previousItemCount = count;
	}

	function resetSession(id: string) {
		if (id === observedSessionId) return;
		observedSessionId = id;
		previousItemCount = 0;
		visibleCount = 20;
		following = true;
		scheduleScroll();
	}

	function followNewTurn(active: boolean) {
		if (active && !wasSending) {
			following = true;
			scheduleScroll();
		}
		wasSending = active;
	}

	function scheduleScroll() {
		if (!mounted || scrollFrame) return;
		scrollFrame = requestAnimationFrame(() => {
			scrollFrame = 0;
			if (following && scrollElement) scrollElement.scrollTop = scrollElement.scrollHeight;
		});
	}

	async function loadEarlier() {
		if (loadingEarlier) return;
		const owner = sessionId;
		const previousHeight = scrollElement.scrollHeight;
		const previousTop = scrollElement.scrollTop;
		following = false;
		loadingEarlier = true;
		visibleCount += 20;
		await tick();
		if (owner === sessionId)
			scrollElement.scrollTop = previousTop + scrollElement.scrollHeight - previousHeight;
		loadingEarlier = false;
	}

	function scrollToLatest() {
		following = true;
		scheduleScroll();
	}

	onMount(() => {
		mounted = true;
		const clock = setInterval(() => {
			if (recovering) now = Date.now();
		}, 1000);
		const observer = new ResizeObserver(scheduleScroll);
		observer.observe(contentElement);
		observer.observe(scrollElement);
		return () => {
			clearInterval(clock);
			mounted = false;
			observer.disconnect();
			cancelAnimationFrame(scrollFrame);
		};
	});
	function askSuggestion(key: string) {
		onSend($t(key));
	}
</script>

<div class="timeline">
	<div
		class="message-scroll"
		bind:this={scrollElement}
		role="log"
		aria-label={$t('researchAgent.chatLabel')}
		aria-busy={loading || sending || deciding || running || recovering}
		on:scroll={(event) => {
			const node = event.currentTarget;
			following = node.scrollHeight - node.scrollTop - node.clientHeight < 64;
		}}
	>
		<div class="message-list" bind:this={contentElement}>
			{#if loading}
				<div class="empty-state" role="status">
					<h3>{$t('researchAgent.loading')}</h3>
				</div>
			{:else if loadError}
				<div class="empty-state" role="alert">
					<h3>{$t('researchAgent.sessionLoadFailed')}</h3>
					<p>{loadError}</p>
					<Button
						label={$t('researchAgent.retrySession')}
						variant="quiet"
						onClick={onRetrySession}
					/>
				</div>
			{:else if messages.length === 0 && !recovering && !responseMessage}
				<div class="empty-state welcome-state">
					<div class="welcome-avatar" aria-hidden="true">AI</div>
					<p class="welcome-eyebrow">{$t('researchAgent.welcomeEyebrow')}</p>
					<h3>{$t('researchAgent.emptyTitle')}</h3>
					<p>{$t('researchAgent.emptyBody')}</p>
					<div class="suggestions">
						{#each suggestionKeys as key (key)}
							<Button
								label={$t(key)}
								variant="quiet"
								className="suggestion-button"
								disabled={!ready || sending}
								onClick={() => askSuggestion(key)}
							/>
						{/each}
					</div>
				</div>
			{:else}
				{#if timelineItems.length > visibleCount}
					<button
						class="earlier-messages"
						type="button"
						disabled={loadingEarlier}
						on:click={loadEarlier}>{$t('researchAgent.earlierMessages')}</button
					>
				{/if}
				{#each visibleItems as item (item.id)}
					{#if item.kind === 'message'}
						{#if item.message.role === 'user'}<UserMessage
								message={item.message}
								disabled={actionsDisabled}
								versions={branches.find((branch) => branch.message_id === item.message.message_id)}
								retryAvailable={unansweredQuestions.has(item.message.message_id)}
								{onFork}
								{onRevise}
								{onSwitchVersion}
							/>{:else if item.message.role === 'assistant'}<AssistantMessage
								message={item.message}
								disabled={actionsDisabled}
								onRegenerate={questionsByAnswer.has(item.message.message_id)
									? () => void onRevise(questionsByAnswer.get(item.message.message_id)!)
									: undefined}
								streaming={(item.message.message_id.startsWith('local-stream-') &&
									(sending || recovering)) ||
									(item.message.message_id === responseMessage?.message_id &&
										responseSnapshot?.status === 'running')}
								incomplete={item.message.message_id === responseMessage?.message_id}
								feedbackState={feedbackByMessage[item.message.message_id]}
								{onFeedback}
								{streamingText}
								progress={liveOperations.length
									? null
									: sending
										? progress
										: (responseMessage && responseSnapshot?.status === 'running') ||
											  (item.message.message_id.startsWith('local-stream-') && recovering)
											? recoveredProgress
											: null}
								{progressHistory}
								{readings}
							/>{/if}
					{:else if item.kind === 'activity'}<div
							class="timeline-item timeline-item--activity"
							data-testid="timeline-activity"
						>
							<ResearchActivity {item} />
						</div>
					{:else if item.kind === 'task_transcript'}
						{@const entries = transcriptsByTask.get(item.task.task_id) ?? []}
						<details
							class="timeline-item timeline-item--activity task-transcript"
							open={item.task.task_id === liveTaskId}
							on:toggle={(event) => {
								if (event.currentTarget.open && item.task.task_id !== liveTaskId)
									onOpenTranscript(item.task.task_id);
							}}
							data-testid={`task-transcript-${item.task.task_id}`}
						>
							<summary>Execution activity</summary>
							{#each entries.filter((entry) => entry.kind === 'narration') as entry (entry.entry_id)}
								<p class="task-transcript__narration">{entry.text}</p>
							{/each}
							{#if entries.length}
								<ResearchActivity
									item={{
										kind: 'activity',
										id: item.id,
										operations: operationsFromTranscript(entries),
										artifacts: [],
										status: transcriptStatus(entries)
									}}
								/>
							{:else if item.task.task_id === liveTaskId && liveOperations.at(-1)}
								{@const operation = liveOperations.at(-1)!}
								<LiveActivityRow {operation} />
							{/if}
						</details>
					{:else if item.kind === 'live_activity'}<div
							class="timeline-item timeline-item--live"
							data-testid="timeline-live-activity"
						>
							<LiveActivityRow operation={item.operation} />
						</div>
					{/if}{/each}
			{/if}

			{#if executionPlan && !loading && !sending && !recovering}
				<ResearchProgress
					progress={{ phase: 'terminal', execution_plan: executionPlan }}
					active={false}
				/>
			{/if}
			{#if pendingApproval}
				<ApprovalPanel call={pendingApproval} {workspaceId} {deciding} onDecide={decide}>
					{#if approvalError}
						<div class="turn-notice failed" role="alert">
							<p>{approvalError}</p>
							<button type="button" disabled={deciding} on:click={onRetrySession}
								>{$t('researchAgent.retrySession')}</button
							>
						</div>
					{/if}
				</ApprovalPanel>
			{/if}
			{#if showRecoveryRow || showReadingRow}
				<AssistantMessage
					message={recoveryMessage}
					recovering={showRecoveryRow && !streamingText}
					streaming={showReadingRow || Boolean(streamingText)}
					{streamingText}
					progress={liveOperations.length ? null : showReadingRow ? progress : recoveredProgress}
					{readings}
					{onFeedback}
				/>
			{/if}
			{#if !loading && !loadError && !pendingApproval && (turnNotice || requestError || recovering)}
				<div
					class="turn-notice"
					class:failed={turnNotice?.isError || Boolean(requestError || recoveryError)}
					role={turnNotice?.isError || requestError || recoveryError ? 'alert' : 'status'}
					data-testid={recovering ? 'research-recovery' : 'turn-notice'}
				>
					{#if turnNotice}
						{#if turnNotice.titleKey}<strong>{$t(turnNotice.titleKey)}</strong>{/if}
						<p>{$t(turnNotice.messageKey)}</p>
						<p class="retained-results">{$t('researchAgent.resultsRetained')}</p>
						{#if turnNotice.canContinue && onContinue}
							<Button
								label={$t('researchAgent.continueResearch')}
								variant="quiet"
								disabled={actionsDisabled}
								onClick={onContinue}><ArrowRight size={16} aria-hidden="true" /></Button
							>
						{/if}
					{:else if recovering}
						{#if requestError || recoveryError}<p>
								{requestError || $t('researchAgent.responseDisconnected')}
							</p>{/if}
						<Button
							label={$t('researchAgent.checkResult')}
							variant="quiet"
							disabled={recoveryLoading}
							onClick={onRefreshRecovery}><RotateCw size={14} aria-hidden="true" /></Button
						>
					{:else}<p>{requestError}</p>{/if}
				</div>
			{/if}
		</div>
	</div>
	{#if !following && messages.length && !pendingApproval}
		<div class="jump-to-latest">
			<IconButton label={$t('researchAgent.latestMessage')} onClick={scrollToLatest}
				>&darr;</IconButton
			>
		</div>
	{/if}
</div>

<style>
	.turn-notice {
		margin: 0 0 18px 48px;
		color: var(--text-secondary);
		font-size: 13px;
		overflow-wrap: anywhere;
	}
	.turn-notice.failed {
		color: var(--danger-text);
	}
	.turn-notice p {
		margin: 4px 0 8px;
	}
	.turn-notice .retained-results {
		color: var(--text-secondary);
	}
	.turn-notice button {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		padding: 7px 12px;
		border: 1px solid var(--border-default);
		border-radius: 4px;
		background: var(--surface-card);
		color: var(--text-primary);
		cursor: pointer;
	}
	.timeline {
		position: relative;
		display: flex;
		flex: 1;
		min-height: 0;
		min-width: 0;
	}
	.jump-to-latest {
		position: absolute;
		bottom: 12px;
		left: 50%;
		transform: translateX(-50%);
		border: 1px solid var(--border-default);
		border-radius: 50%;
		background: var(--surface-card);
		box-shadow: var(--shadow-sm);
	}
	.earlier-messages {
		display: block;
		margin: 0 auto 24px;
		padding: 8px 12px;
		border: 1px solid var(--border-default);
		border-radius: 6px;
		background: var(--surface-card);
		color: var(--text-secondary);
		font-size: 12px;
		cursor: pointer;
	}
	.earlier-messages:hover:not(:disabled) {
		color: var(--brand-primary);
		border-color: var(--brand-border);
	}
	.task-transcript {
		margin: 0 0 18px 48px;
		padding: 10px 14px;
		border: 1px solid var(--border-default);
		border-radius: 8px;
		background: var(--surface-card);
	}
	.task-transcript summary {
		cursor: pointer;
		color: var(--text-secondary);
		font-size: 12px;
		font-weight: 600;
	}
	.task-transcript__narration {
		margin: 10px 0 4px;
		color: var(--text-secondary);
		font-size: 13px;
	}
	button:disabled {
		cursor: not-allowed;
		opacity: 0.55;
	}

	.message-scroll {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		padding: 0 32px;
		scroll-behavior: auto;
		overflow-anchor: none;
	}

	.message-list {
		width: min(100%, 900px);
		margin: 0 auto;
		padding: 36px 0 52px;
	}

	.empty-state {
		max-width: 620px;
		margin: 88px auto 0;
		text-align: center;
	}

	.welcome-state {
		display: flex;
		align-items: center;
		flex-direction: column;
	}

	.welcome-avatar {
		display: grid;
		place-items: center;
		width: 48px;
		height: 48px;
		border: 1px solid var(--brand-border);
		border-radius: 50%;
		background: var(--brand-soft);
		color: var(--brand-primary);
		font-size: 12px;
		font-weight: 800;
		letter-spacing: 0;
	}

	.welcome-eyebrow {
		margin: 16px 0 0;
		color: var(--brand-primary);
		font-size: 11px;
		font-weight: 800;
		letter-spacing: 0;
		text-transform: uppercase;
	}

	.empty-state h3 {
		margin: 0;
		font-size: 20px;
	}

	.empty-state > p {
		margin: 8px 0 0;
		color: var(--text-secondary);
		font-size: 14px;
	}

	.suggestions {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 8px;
		margin-top: 22px;
	}

	.suggestions :global(.suggestion-button) {
		width: 100%;
		min-height: 46px;
		padding: 10px 12px;
		border: 1px solid var(--border-strong);
		border-radius: 6px;
		background: var(--surface-card);
		color: var(--text-primary);
		font-weight: 400;
		text-align: left;
	}

	.suggestions :global(.suggestion-button:hover:not(:disabled)) {
		border-color: var(--brand-border);
		background: var(--brand-soft);
	}

	@media (max-width: 820px) {
		.message-scroll {
			padding-left: 18px;
			padding-right: 18px;
		}
	}

	@media (max-width: 560px) {
		.suggestions {
			grid-template-columns: 1fr;
		}
	}
</style>
