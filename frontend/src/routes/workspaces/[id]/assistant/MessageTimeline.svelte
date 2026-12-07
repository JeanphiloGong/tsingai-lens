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
		getTurnNotice
	} from '$lib/research/conversationPresentation';
	import { ArrowRight, RotateCw } from '@lucide/svelte';
	import type {
		Operation,
		ChatProgress,
		AgentTurn,
		TaskSnapshot,
		TaskTranscriptState,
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
	import ApprovalPanel from './ApprovalPanel.svelte';
	type TimelineItem = ReturnType<typeof buildChatPresentation>[number] & {
		task?: TaskMessageLink;
	};
	export let messages: ConversationMessage[] = [];
	export let tasks: TaskMessageLink[] = [];
	export let transcriptsByTask = new Map<string, TaskTranscriptState>();
	export let liveTaskId: string | null = null;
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
	$: currentTaskId = liveTaskId ?? (running ? responseSnapshot?.task_id : null);
	let timelineItems: TimelineItem[] = [];
	$: timelineItems = (() => {
		const visibleIds = new Set(messages.map((message) => message.message_id));
		const visibleTasks = tasks.filter(
			(task) => task.trigger_message_id && visibleIds.has(task.trigger_message_id)
		);
		const byAnswer = new Map(
			visibleTasks
				.filter((task) => task.final_message_id)
				.map((task) => [task.final_message_id, task])
		);
		const lastQuestion = messages.findLast((message) => message.role === 'user');
		const tail = messages.at(-1);
		const draft = tail?.message_id.startsWith('local-stream-') ? tail : null;
		const attachedTaskIds = new SvelteSet<string>();
		const items: TimelineItem[] = [];
		let questionId = '';
		for (const item of conversationItems) {
			if (item.kind === 'activity') {
				if (!visibleTasks.some((task) => task.trigger_message_id === questionId)) items.push(item);
				continue;
			}
			const message = item.message;
			if (message.role !== 'user') {
				const task =
					byAnswer.get(message.message_id) ??
					(!!currentTaskId && message.message_id.startsWith('local-stream-')
						? visibleTasks.find((candidate) => candidate.task_id === currentTaskId)
						: undefined);
				if (task) {
					if (attachedTaskIds.has(task.task_id)) continue;
					attachedTaskIds.add(task.task_id);
					items.push({ ...item, id: `task-${task.task_id}`, task });
				} else {
					items.push(item);
				}
				continue;
			}
			items.push(item);
			questionId = message.message_id;
			for (const task of visibleTasks) {
				if (
					task.trigger_message_id !== questionId ||
					(task.final_message_id && visibleIds.has(task.final_message_id))
				)
					continue;
				const live = task.task_id === currentTaskId;
				const entries = transcriptsByTask.get(task.task_id)?.items ?? [];
				if (!live && !entries.some((entry) => entry.kind !== 'final_message_ref')) continue;
				const transient = live && questionId === lastQuestion?.message_id ? draft : null;
				const snapshot = responseSnapshot?.task_id === task.task_id ? responseMessage : null;
				attachedTaskIds.add(task.task_id);
				items.push({
					kind: 'message',
					id: `task-${task.task_id}`,
					task,
					message: transient ??
						snapshot ?? { ...recoveryMessage, message_id: `local-task-${task.task_id}` }
				});
			}
		}
		return items;
	})();
	$: hasLiveTaskRow =
		!!currentTaskId && timelineItems.some((item) => item.task?.task_id === currentTaskId);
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
		if (!mounted || !following || scrollFrame) return;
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
		on:wheel|passive={(event) => {
			if (event.deltaY < 0 && scrollElement.scrollHeight > scrollElement.clientHeight)
				following = false;
		}}
		on:scroll={(event) => {
			const node = event.currentTarget;
			following = node.scrollHeight - node.scrollTop - node.clientHeight <= 2;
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
						{@const task = item.task}
						{@const live = !!task && task.task_id === currentTaskId && !task.final_message_id}
						{@const entries = task ? (transcriptsByTask.get(task.task_id)?.items ?? []) : []}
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
								taskId={task?.task_id}
								taskPolicy={task?.policy}
								{entries}
								{live}
								streaming={live ||
									(item.message.message_id.startsWith('local-stream-') &&
										(sending || recovering)) ||
									(item.message.message_id === responseMessage?.message_id &&
										responseSnapshot?.status === 'running')}
								incomplete={item.message.message_id === responseMessage?.message_id}
								feedbackState={feedbackByMessage[item.message.message_id]}
								{onFeedback}
								{streamingText}
								progress={entries.length
									? null
									: sending
										? progress
										: live ||
											  (responseMessage && responseSnapshot?.status === 'running') ||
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
							<ResearchActivity {item} messageArtifacts={item.artifacts} />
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
			{#if !hasLiveTaskRow && (showRecoveryRow || showReadingRow)}
				<AssistantMessage
					message={recoveryMessage}
					recovering={showRecoveryRow && !streamingText}
					streaming={showReadingRow || Boolean(streamingText)}
					{streamingText}
					progress={showReadingRow ? progress : recoveredProgress}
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
