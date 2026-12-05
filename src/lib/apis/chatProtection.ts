import { requestChatDeleteConfirmation } from '$lib/stores/chatDeleteConfirmation';

// All chat deletion surfaces share the server's challenge, including batch and folder actions.
export const fetchProtectedChatDelete = async (url: string, options: RequestInit) => {
	const response = await fetch(url, options);
	if (response.status !== 409) return response;
	const challenge = await response
		.clone()
		.json()
		.catch(() => null);
	if (challenge?.detail?.code !== 'important_chat_confirmation_required') return response;
	const confirmation = await requestChatDeleteConfirmation(challenge.detail);
	if (confirmation === null) throw { detail: '已取消删除重要聊天。' };
	const headers = new Headers(options.headers);
	headers.set('X-Chat-Delete-Confirmation', encodeURIComponent(confirmation));
	return fetch(url, { ...options, headers });
};
