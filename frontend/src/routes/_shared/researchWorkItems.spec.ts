import { beforeEach, describe, expect, it, vi } from 'vitest';
import { readTaskEvents } from '$lib/agent/api';
import { requestJson } from './api';
import { runObjectiveStage, type ObjectiveWorkItem } from './researchWorkItems';

vi.mock('./api', () => ({ requestJson: vi.fn() }));
vi.mock('$lib/agent/api', () => ({ readTaskEvents: vi.fn() }));

const path = '/research-work-items/study/tasks';
const signal = new AbortController().signal;
const stage: ObjectiveWorkItem = {
	work_item_id: 'study',
	status: 'active',
	current_stage: 'selecting_experiments',
	revision: 1,
	requires_user_confirmation: false,
	blocked_reason: null,
	document_count: 2,
	task_id: null,
	task_status: null,
	error_code: null
};

describe('objective stage execution', () => {
	beforeEach(() => vi.resetAllMocks());

	it.each(['accepted', 'running'])('reconnects to the %s task without a POST', async (status) => {
		await runObjectiveStage(
			{ ...stage, task_id: 'previous', task_status: status },
			signal,
			vi.fn()
		);
		expect(requestJson).not.toHaveBeenCalled();
		expect(readTaskEvents).toHaveBeenCalledWith(
			`${path}/previous/events?after_revision=0`,
			signal,
			expect.any(Function)
		);
	});

	it.each(['accepted', 'running'])('opens the %s task returned on start', async (status) => {
		vi.mocked(requestJson).mockResolvedValue({ task_id: 'current', status });
		await runObjectiveStage(stage, signal, vi.fn());
		expect(requestJson).toHaveBeenCalledWith(path, {
			method: 'POST',
			signal,
			body: JSON.stringify({ expected_revision: 1 })
		});
		expect(readTaskEvents).toHaveBeenCalledWith(
			`${path}/current/events?after_revision=0`,
			signal,
			expect.any(Function)
		);
	});

	it.each(['failed', 'cancelled', 'completed'])('names the %s attempt on retry', async (status) => {
		vi.mocked(requestJson).mockResolvedValue({ task_id: 'new', status: 'accepted' });
		await runObjectiveStage(
			{
				...stage,
				task_id: 'previous',
				task_status: status,
				blocked_reason: status === 'completed' ? 'research_selection_reference_invalid' : null
			},
			signal,
			vi.fn(),
			'retry'
		);
		expect(requestJson).toHaveBeenCalledWith(path, {
			method: 'POST',
			signal,
			body: JSON.stringify({ expected_revision: 1, retry_task_id: 'previous' })
		});
		expect(readTaskEvents).toHaveBeenCalledWith(
			`${path}/new/events?after_revision=0`,
			signal,
			expect.any(Function)
		);
	});

	it('only revalidates the exact rejected attempt and never opens its stream', async () => {
		const item = {
			...stage,
			task_id: 'draft',
			task_status: 'completed',
			blocked_reason: 'research_selection_reference_invalid'
		};
		vi.mocked(requestJson).mockResolvedValue({ task_id: 'draft', status: 'completed' });
		await expect(runObjectiveStage(item, signal, vi.fn())).rejects.toThrow();
		await runObjectiveStage(item, signal, vi.fn(), 'revalidate');
		expect(requestJson).toHaveBeenCalledTimes(1);
		expect(requestJson).toHaveBeenCalledWith(path, {
			method: 'POST',
			signal,
			body: JSON.stringify({ expected_revision: 1, revalidate_task_id: 'draft' })
		});
		vi.mocked(requestJson).mockResolvedValue({ task_id: 'replacement', status: 'accepted' });
		await expect(runObjectiveStage(item, signal, vi.fn(), 'revalidate')).rejects.toThrow();
		expect(readTaskEvents).not.toHaveBeenCalled();
	});

	it('preserves operations that need reconciliation', async () => {
		const item = {
			...stage,
			task_id: 'draft',
			task_status: 'failed',
			error_code: 'needs_reconciliation'
		};
		await expect(runObjectiveStage(item, signal, vi.fn(), 'retry')).rejects.toThrow();
		expect(requestJson).not.toHaveBeenCalled();
		expect(readTaskEvents).not.toHaveBeenCalled();
	});

	it('validates a saved draft without asking for another attempt or opening a stream', async () => {
		vi.mocked(requestJson).mockResolvedValue({ task_id: 'draft', status: 'completed' });
		await runObjectiveStage(
			{ ...stage, task_id: 'draft', task_status: 'completed' },
			signal,
			vi.fn()
		);
		expect(requestJson).toHaveBeenCalledWith(path, {
			method: 'POST',
			signal,
			body: JSON.stringify({ expected_revision: 1 })
		});
		expect(readTaskEvents).not.toHaveBeenCalled();
	});
});
