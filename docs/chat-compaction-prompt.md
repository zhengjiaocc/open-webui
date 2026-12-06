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

## Compaction visibility

When compaction is enabled, the chat's Status popover shows whether context is
not compacted, compacting, completed, or failed. The selected branch's compaction
history appears as a scrollable list below its context usage and chat ID. Each
record opens a large detail dialog to show its summary and saved prompt. The current saved prompt and its
source appear in a separate disclosure above the list. This replaces the row
above the composer, leaving the message input unobstructed. Manual compaction
shows progress in the Status popover too. A stopped progress item is not shown
as running after the reply finishes. Automatic success markers stay in the reply
instead of disappearing as soon as summarization finishes.

The displayed token count is an estimate of active context. It follows whole-chat
and tool-loop checkpoints, excludes display-only compaction markers, and ignores
provider usage recorded before a manual checkpoint until a newer reply reports
usage. It is not an exact provider tokenizer count. Original messages remain
available in the transcript; compaction changes what is sent to the model.

Additional checks:
`python backend/tests/test_compaction_visibility.py`,
`python backend/tests/test_deepseek_compaction.py`, and
`npx vitest run src/lib/utils/contextUsage.test.ts`.

### History and prompt details

The existing Status button opens **Compaction history (count)** and **Current
compaction prompt** directly inside its popover. The `/status` panel reuses the
same list. A read-only, authenticated
`GET /api/v1/chats/{id}/compactions?current_id=...` resolves only an accessible
chat and a message belonging to it. It returns the selected branch's saved
checkpoints/tool-loop summaries and the currently configured prompt template,
without expanding any template variables into message bodies. This explicit
request loads history independently of transcript pagination.

Counts describe saved evidence, not a guaranteed historical execution count:
checkpoints may have been overwritten, and old runs did not preserve an audit
log or prompt snapshots. Automatic response labels duplicating a whole-message
checkpoint are counted once. The listed timestamps belong to associated messages,
not necessarily to the time compaction ran. The prompt disclosure identifies chat/global/
built-in configuration and describes the next compaction, not historical prompts.
No existing conversations or summary contents need to be edited or regenerated.

### Per-run snapshots and large detail dialog

Select a history row's **View details** to open a wide modal with separate summary
and per-run prompt tabs. The current-prompt row opens the same large reading view.
From this version onward successful automatic, manual, and tool-loop compactions
save a unique run ID, resolved prompt template/source, actual summary model,
start/completion times, and whether cached-history, summary-prompt, or local-text
fallback produced the summary. Templates retain variables instead of duplicating
expanded conversation text. Whole-message runs append to message metadata, so
repeated compaction at one boundary retains earlier runs. Tool-loop output stores
the same snapshot. The history API deduplicates matching run IDs.

Existing records remain explicitly marked as missing prompt/model snapshots;
current configuration is never substituted for historical evidence. Reading the
modal is read-only and does not regenerate summaries or execute compaction.

### Summarizer failure handling

A provider error or empty summary never commits a truncated 4000-character
local-text fallback as a successful checkpoint. Automatic compaction stops the
current generation before the next chat-model call; original history, the last
successful checkpoint, and completed tool results are retained. A visible error
and toast identify the actual compaction model and a bounded failure category
(balance, authentication, rate limit, or generic provider failure), without
exposing raw provider responses. Manual compaction returns the same structured
error without saving a replacement.

Both preparation paths and tool-loop continuations propagate failure. Request-local
failure state prevents retries, background model tasks, and automatic queue
processing. The frontend retains the structured failure after reload and leaves
queued messages waiting until the user retries or sends a new request. A fresh
request can attempt compaction after the provider recovers. Existing fallback
records remain unchanged and labelled as fallback.

Regressions exercise empty/error responses, no checkpoint write on failure,
blocked model continuations, retained tool results, queue/task suppression,
localized notification text, and a fresh request being allowed to compact.
