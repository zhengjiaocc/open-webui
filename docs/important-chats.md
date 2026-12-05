# Important chats

Work on branch `codex/important-chat-delete-confirmation`.

The sidebar, folder chat menu and conversation menu offer **标记为重要 / 取消重要标记**. Important chats display a star in the sidebar. The flag is persisted in the existing `chat.meta.important` field, independent of pinning, archiving and folder priority; no schema migration is needed. Only the owner may change it.

Deleting an important chat requires typing **删除重要聊天** exactly. The server returns a 409 challenge before stopping tasks or deleting records. The frontend displays a shared dialog listing affected important chats, enables confirmation only for an exact match, and sends the encoded confirmation header on the retry. Cancel, Escape and clicking outside send no retry; Enter cannot bypass the text check.

Single chat deletion (including archived chats and admin views), sidebar batch deletion, clearing all chats and deleting a folder subtree with its contents use the same confirmation. Ordinary chats retain their existing deletion flow. Removing a folder without deleting its contents does not require the extra confirmation. Bulk operations touching important chats are blocked before deletion begins; individual sidebar batch requests prompt when each important chat is reached.

This is an accident-prevention feature, not an extra authentication factor. API clients must explicitly supply `X-Chat-Delete-Confirmation` with `encodeURIComponent('删除重要聊天')` for protected deletions. Existing user/owner permissions still apply.

Validation:

```sh
python backend/tests/test_important_chat_protection.py
npx vitest run src/lib/apis/chatProtection.test.ts
npm run build
```
