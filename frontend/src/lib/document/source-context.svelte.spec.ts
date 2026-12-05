import { beforeEach, describe, expect, it } from 'vitest';
import {
	readPendingChatSourceContexts,
	storePendingChatSourceContexts,
	withChatReturnTo,
	type ChatSourceContext
} from '$lib/document/source-context';
import type { ConversationMessage } from '$lib/conversation/api';

const source: ChatSourceContext = {
	resource_ref: { resource_type: 'source', resource_id: 'doc_1:results', href: null },
	workspace_id: 'col_123',
	document_id: 'doc_1',
	document_title: 'LPBF study',
	source_kind: 'text_window',
	source_ref: 'results',
	page: 3,
	quote: 'The grain size decreased after heat treatment.',
	heading_path: 'Results',
	quote_truncated: false
};
const question: ConversationMessage = {
	message_id: 'old_question',
	conversation_id: 'chat_1',
	role: 'user',
	content: 'Explain this grain-size result',
	created_at: '2026-09-09T08:00:00Z',
	tool_call_id: null,
	tool_calls: [],
	tool_result: null,
	source_contexts: [source]
};
const answer: ConversationMessage = {
	...question,
	message_id: 'old_answer',
	role: 'assistant',
	content: 'Prior answer',
	source_contexts: []
};

describe('pending Source recovery', () => {
	beforeEach(() => sessionStorage.clear());

	it('keeps all selected blocks until the entire submission is persisted', () => {
		const methods = {
			...source,
			source_ref: 'methods',
			heading_path: 'Methods',
			quote: 'Samples were heat treated.',
			resource_ref: { ...source.resource_ref, resource_id: 'doc_1:methods' }
		};
		storePendingChatSourceContexts('user_1', 'col_123', [source, methods], {
			conversation_id: 'chat_1',
			content: question.content,
			after_message_id: null
		});
		expect(
			readPendingChatSourceContexts('user_1', 'col_123', {
				sessionId: 'chat_1',
				messages: [question]
			})
		).toEqual([source, methods]);
		expect(
			readPendingChatSourceContexts('user_1', 'col_123', {
				sessionId: 'chat_1',
				messages: [{ ...question, source_contexts: [source, methods] }]
			})
		).toEqual([]);
	});

	it('retains a deliberately reselected Source even if the same source and question were previously sent', () => {
		storePendingChatSourceContexts('user_1', 'col_123', [source], {
			conversation_id: 'chat_1',
			content: question.content,
			after_message_id: null
		});
		storePendingChatSourceContexts('user_1', 'col_123', [source]);
		expect(
			readPendingChatSourceContexts('user_1', 'col_123', {
				sessionId: 'chat_1',
				messages: [question, answer]
			})
		).toEqual([source]);
	});

	it('only consumes the current submission after its preceding message, including after reload', () => {
		storePendingChatSourceContexts('user_1', 'col_123', [source], {
			conversation_id: 'chat_1',
			content: question.content,
			after_message_id: answer.message_id
		});
		expect(
			readPendingChatSourceContexts('user_1', 'col_123', {
				sessionId: 'chat_1',
				messages: [question, answer]
			})
		).toEqual([source]);
		expect(
			readPendingChatSourceContexts('user_1', 'col_123', {
				sessionId: 'chat_1',
				messages: [question, answer, { ...question, message_id: 'new_question' }]
			})
		).toEqual([]);
		expect(readPendingChatSourceContexts('user_1', 'col_123')).toEqual([]);
	});

	it('keeps submitted Sources recoverable only in their original conversation', () => {
		storePendingChatSourceContexts('user_1', 'col_123', [source], {
			conversation_id: 'chat_1',
			content: question.content,
			after_message_id: null
		});
		expect(
			readPendingChatSourceContexts('user_1', 'col_123', {
				sessionId: 'chat_2',
				messages: [{ ...question, conversation_id: 'chat_2' }]
			})
		).toEqual([]);
		expect(readPendingChatSourceContexts('user_1', 'col_123')).toEqual([]);
		expect(
			readPendingChatSourceContexts('user_1', 'col_123', {
				sessionId: 'chat_1',
				messages: []
			})
		).toEqual([source]);
	});
});

describe('reader navigation', () => {
	it('preserves the standalone chat route for Source links', () => {
		expect(
			withChatReturnTo(
				'/workspaces/col_123/documents/doc_1?source_ref=results',
				'/workspaces/col_123/assistant'
			)
		).toBe(
			'/workspaces/col_123/documents/doc_1?source_ref=results&return_to=%2Fworkspaces%2Fcol_123%2Fassistant'
		);
	});
});
