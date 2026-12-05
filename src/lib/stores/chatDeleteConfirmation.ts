import { writable } from 'svelte/store';

export type ChatDeleteChallenge = {
	phrase: string;
	chats: { id: string; title: string }[];
};

export const chatDeleteConfirmation = writable<ChatDeleteChallenge | null>(null);
export const importantChatOverrides = writable<Record<string, boolean>>({});
let resolvePending: ((value: string | null) => void) | null = null;
let queue = Promise.resolve();

export const finishChatDeleteConfirmation = (value: string | null) => {
	resolvePending?.(value);
	resolvePending = null;
	chatDeleteConfirmation.set(null);
};

export const requestChatDeleteConfirmation = (
	challenge: ChatDeleteChallenge
): Promise<string | null> => {
	const result = queue.then(
		() =>
			new Promise<string | null>((resolve) => {
				resolvePending = resolve;
				chatDeleteConfirmation.set(challenge);
			})
	);
	queue = result.then(() => undefined);
	return result;
};
