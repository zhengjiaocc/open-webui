import { afterEach, describe, expect, it, vi } from 'vitest';
import { get } from 'svelte/store';
import { fetchProtectedChatDelete } from './chatProtection';
import {
	chatDeleteConfirmation,
	finishChatDeleteConfirmation
} from '../stores/chatDeleteConfirmation';

const challenge = {
	detail: {
		code: 'important_chat_confirmation_required',
		phrase: '删除重要聊天',
		chats: [{ id: '1', title: 'Keep me' }]
	}
};

afterEach(() => {
	finishChatDeleteConfirmation(null);
	vi.unstubAllGlobals();
});

describe('protected chat deletion', () => {
	it('only retries with encoded confirmation after the user confirms', async () => {
		const fetch = vi
			.fn()
			.mockResolvedValueOnce(new Response(JSON.stringify(challenge), { status: 409 }))
			.mockResolvedValueOnce(new Response('true'));
		vi.stubGlobal('fetch', fetch);
		const request = fetchProtectedChatDelete('/chats/1', {
			method: 'DELETE',
			headers: { authorization: 'Bearer test' }
		});
		await vi.waitFor(() => expect(get(chatDeleteConfirmation)?.chats[0].title).toBe('Keep me'));
		expect(fetch).toHaveBeenCalledTimes(1);
		finishChatDeleteConfirmation('删除重要聊天');
		expect((await request).status).toBe(200);
		const options = fetch.mock.calls[1][1];
		expect(options.headers.get('X-Chat-Delete-Confirmation')).toBe(
			encodeURIComponent('删除重要聊天')
		);
		expect(options.headers.get('authorization')).toBe('Bearer test');
	});

	it('cancel sends no second delete request', async () => {
		const fetch = vi
			.fn()
			.mockResolvedValue(new Response(JSON.stringify(challenge), { status: 409 }));
		vi.stubGlobal('fetch', fetch);
		const request = fetchProtectedChatDelete('/chats/', { method: 'DELETE' });
		const failure = expect(request).rejects.toEqual({ detail: '已取消删除重要聊天。' });
		await vi.waitFor(() => expect(get(chatDeleteConfirmation)).not.toBeNull());
		finishChatDeleteConfirmation(null);
		await failure;
		expect(fetch).toHaveBeenCalledTimes(1);
	});

	it('ordinary chats do not show the typed confirmation', async () => {
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('true')));
		expect((await fetchProtectedChatDelete('/chats/ordinary', { method: 'DELETE' })).status).toBe(
			200
		);
		expect(get(chatDeleteConfirmation)).toBeNull();
	});
});
