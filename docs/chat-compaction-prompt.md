# Per-chat compaction prompt

Open the current chat's controls and expand **Chat Compaction Prompt**. Enter
summarization instructions, then leave the field to save. The value is stored
with that chat's parameters and restored when reopening the chat.

An empty field uses the administrator's global compaction prompt. A nonempty
field replaces it for the next automatic compaction, compaction within a tool
loop, or manual `/compact`. Existing summaries are not regenerated. To preserve
details needed for future replies, specify them before those messages are
summarized. Original chat messages remain stored.

Plain instructions work without template variables: the previous summary,
messages being summarized, and recent retained messages are appended
automatically. Full templates can use `{{PREVIOUS_SUMMARY}}`,
`{{COMPACTED_MESSAGES}}`, and `{{RECENT_MESSAGES}}`, or `{{MESSAGES}}` for
the combined messages. These variables are rendered by the existing compaction
pipeline. A chat-specific template does not change the model's ordinary system
prompt or other chats.

The setting is visible when context compaction is enabled and the user can
edit chat parameters. Saved chats persist changes; temporary chats keep them
only for their session. Shared-chat persistence follows existing parameter
editing permissions.

Validation: `python backend/tests/test_chat_compaction_prompt.py`.
