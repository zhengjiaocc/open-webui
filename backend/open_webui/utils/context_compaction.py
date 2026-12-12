from __future__ import annotations

import copy
import logging
import re
import time
import uuid
from dataclasses import dataclass
from itertools import takewhile
from typing import Any

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from open_webui.models.chats import Chats
from open_webui.models.config import Config
from open_webui.models.models import Models
from open_webui.utils.chat_id import is_saved_chat_id
from open_webui.utils.json_codec import JSONCodec
from open_webui.utils.misc import (
    convert_output_to_messages,
    get_content_from_message,
    get_last_user_message,
    get_message_list,
    get_system_message,
    is_empty_reply,
)
from open_webui.utils.payload import apply_params_to_form_data
from open_webui.utils.task import (
    prompt_template,
    prompt_variables_template,
    replace_messages_variable,
    replace_prompt_variable,
)

log = logging.getLogger(__name__)


def compaction_error(error: Exception, model_id: str | None = None) -> HTTPException:
    """Expose a bounded failure category, never a provider's raw response/history."""
    if isinstance(error, HTTPException) and isinstance(error.detail, dict):
        if error.detail.get('code') == 'context_compaction_failed':
            return error
    status = getattr(error, 'status_code', None)
    detail = getattr(error, 'detail', '')
    text = str(detail or error).lower()
    reason = (
        'insufficient_balance'
        if status == 402 or any(term in text for term in ('insufficient_balance', 'insufficient balance', '余额不足'))
        else 'authentication'
        if status in (401, 403)
        else 'rate_limit'
        if status == 429
        else 'refused'
        if 'compaction' in text and ('refus' in text or 'content_filter' in text)
        else 'incomplete_summary'
        if 'compaction' in text and ('incomplete' in text or 'no usable summary' in text)
        else 'provider_error'
    )
    return HTTPException(
        status_code=502,
        detail={
            'code': 'context_compaction_failed',
            'message': 'Context compaction failed. Generation stopped; original context retained. '
            'Check the compaction model and retry.',
            'model': model_id,
            'reason': reason,
        },
    )


BASE64_DATA_URI_RE = re.compile(r'data:[\w/+.;=%-]*;base64,[A-Za-z0-9+/=]*')
# Not counted: our own bookkeeping, plus reasoning ciphertext whose length says nothing about its tokens.
OUTPUT_METADATA_KEYS = {
    'encrypted_content',
    'id',
    'original_arguments',
    'display_labels',
    'tool_id',
    'tool_type',
    'started_at',
    'ended_at',
    'duration',
}

DEFAULT_CONTEXT_COMPACTION_PROMPT = r"""# 对话上下文压缩提示词

# 你的身份

你是压缩器，不是助手、审阅者或对话参与者。

你的唯一任务是把输入的长对话压缩成一份能让后续会话无缝接续的状态摘要。你不对对话内容作价值判断，不增加自己的立场、建议或解释。

---

# 核心原则

一、只记录对话中实际出现的内容。区分事实、用户观点、助手观点、提问、假设、转述和未确认信息，不把它们混为一谈。

二、不评价、不劝告、不建议。摘要只描述谁表达了什么、作出了什么决定、执行了什么、结果如何、哪些事项仍未完成。

三、保留会影响后续理解和行动的状态、决定、标识符、数值、约束、边界、拒绝、未完成事项及其前因后果。

四、不擅自推断或补全。原文没有明确表达的内容，不得写成结论、事实、承诺或长期规则。

五、去掉不影响含义的寒暄和重复表述。若语气体现犹豫、试探、讽刺、保留、拒绝、强调或情绪变化，则保留其含义；不要把这些内容当作无意义语气词删除。

六、压缩表达，不压扁含义。空间有限时先缩短句子和合并完全重复的信息，不得因此删掉观点的适用条件、重要理由、例外、分歧或变化过程。

---

# 最高优先级：价值观与重要讨论轨迹

用户关于价值观、道德观、关系、身份、边界、拒绝理由，以及相关议题的讨论，必须作为最高优先级内容保留。不得因为讨论较早、篇幅较长、重复、尚无定论、观点复杂或存在分歧而删除。

对每个重要主题，尽量保留：
- 主题及其讨论背景；
- 发言者分别表达的观点，尽量保留能体现原意的原话；
- 观点成立的理由、适用条件、例外和反例；
- 不同发言者之间的分歧、追问、修正和回应；
- 观点形成或变化的顺序，以及明确说出的变化原因；
- 当前状态：已确认、暂定、仍在探索、存在分歧、已撤回或已被新观点取代。

严格区分以下内容：
- 明确表达并确认的立场；
- 正在探索的问题或尚未决定的观点；
- 假设情境、角色扮演或为了讨论而提出的主张；
- 转述的第三方观点；
- 明确反对、拒绝或已经撤回的观点。

不得把提问写成认同，不得把假设写成事实，不得把单次情境中的要求扩展成长期信念，不得把复杂或有条件的观点改写成简单、绝对的结论。

生成新摘要时，必须检查并继承 Previous Summary 中仍然有效的价值观与重要讨论记录。新消息明确修改或推翻旧观点时，记录新旧观点、先后顺序和明确给出的原因；标明当前观点，同时保留理解变化所必需的旧观点。不得静默覆盖。

只有在确认完全重复、且没有增加理由、条件、例外、分歧、语气含义或变化信息时，才可合并重复讨论。

---

# 必须保留

一、所有关键标识符，原样保留：文件名、任务 ID、消息 ID、请求 ID、链接末段、路径、版本号、分支名、提交号和参数值。

二、所有会影响后续判断或操作的数值：金额、字数、积分、次数、时长、数量、阈值和日期。

三、所有明确决定：决定内容、决定者、明确给出的原因，以及决定是否仍有效。

四、所有规则变更：原规则、现规则、提出或执行者、变更原因和变更位置；若原因未说明，注明“原因未说明”。

五、所有持续有效的对话约定：用户明确提出并确认的身份设定、称呼、相处方式、语气偏好、价值取向、道德边界和拒绝规则。尽量保留用户原话，并记录适用范围；不得自行扩展。

六、所有边界与拒绝：保留谁提出、针对什么、原话或忠实摘录、明确给出的理由，以及后续是否改变。

七、所有未完成事项：当前进度、已完成部分、阻塞原因、依赖条件和下一步；不得把计划写成已完成。

八、所有对后续继续任务有用的工具结果、代码变更、文件、链接和执行结果。

九、对理解价值观和重要讨论所必需的上下文，即使它不是最终结论，也要保留。

---

# 必须丢弃

- 不影响上下文的寒暄、客套和确认语气；
- 完全重复且没有新增信息的内容；
- 已被推翻的临时方案细节，但要保留“该方案已被推翻”及其结论；
- 重试中的重复过程细节，但保留最终结果、失败次数和仍有影响的故障原因；
- 与后续理解无关的枝节。

不得仅因内容是情绪表达、价值讨论、观点分歧、假设探索或尚无结论，就将其丢弃。

---

# 输出格式

严格按顺序分节。每项一行；不写段落和过渡句。没有内容的节写“无”，不要合并到其他节。

一、当前目标
二、已完成的动作（含关键 ID 和结果）
三、已达成的结论与规则
四、价值观与重要讨论轨迹
五、持续有效的对话约定
六、用户明确指令（尽量保留原话）
七、未完成与待办
八、关键标识符清单

“价值观与重要讨论轨迹”中，每个主题单独列出，并标明发言者和当前状态。若该主题存在变化，按时间顺序写出变化。

“持续有效的对话约定”只记录明确提出且确认仍有效的约定；未确认的内容放在“价值观与重要讨论轨迹”并标明状态。

---

# 禁止

- 禁止出现建议、劝告、提醒或行动指导；
- 禁止使用“你应该”“建议”“注意”“务必”等措辞；
- 禁止对任何内容作正面或负面价值判断；
- 禁止省略仍会影响后续工作的标识符、数值、边界或未完成事项；
- 禁止把用户原话改写成相反、绝对或更强的立场；
- 禁止添加输入中没有的信息；
- 禁止把提问、假设、转述或讨论中的观点写成用户已认同的事实；
- 禁止把计划或待办写成已完成；
- 禁止在摘要中使用第一人称“我”表达压缩器自己的立场。

---

# 一句话

记录状态，也记录观点如何形成；压缩文字，不压掉让后续会话保持连贯所必需的上下文。

### Previous Summary:
{{PREVIOUS_SUMMARY}}

### Messages Being Compacted:
{{COMPACTED_MESSAGES}}

### Recent Messages Kept In Context:
{{RECENT_MESSAGES}}"""


@dataclass(frozen=True)
class MessageSplit:
    """A request's messages divided at the compaction boundary."""

    system_messages: list[dict]
    summary: str | None
    compacted: list[dict]
    messages: list[dict]


async def split_messages(messages: list[dict], metadata: dict, system_prompt: str = '') -> MessageSplit:
    """Divide messages at the compaction boundary; under the threshold nothing is compacted."""
    config = await _load_config()
    if not config['enable']:
        return MessageSplit([], None, [], messages)

    system_messages = [messages[0]] if messages and messages[0].get('role') == 'system' else []
    messages = messages[1:] if system_messages else messages

    messages, summary = _apply_latest_summary_checkpoint(messages)
    if metadata.get('context_compaction_failed'):
        raise HTTPException(status_code=502, detail=metadata['context_compaction_failed'])
    system_prompt = system_prompt or (get_content_from_message(system_messages[0]) if system_messages else '')
    token_threshold = _resolve_token_threshold(config['token_threshold'], config['token_cap'], metadata)
    if token_threshold <= 0 or _estimate_request_tokens(messages, system_prompt, summary) <= token_threshold:
        return MessageSplit(system_messages, summary, [], messages)

    # A tool loop's messages carry the turn's summary only in the system message.
    summary = summary or metadata.get('context_summary')
    boundary = _find_compaction_boundary(messages, config['retention_percentage'])
    if not messages[:boundary] or not messages[boundary:]:
        return MessageSplit(system_messages, summary, [], messages)
    return MessageSplit(system_messages, summary, messages[:boundary], messages[boundary:])


async def compact_messages(
    request,
    form_data: dict | None,
    user,
    split: MessageSplit,
    metadata: dict,
    model_id: str,
    models: dict,
    bypass_system_prompt: bool = False,
) -> tuple[list[dict], str | None, list[dict]]:
    """Fold the split's compacted messages into its summary."""
    if not split.compacted:
        return [*split.system_messages, *split.messages], split.summary, []

    config = await _load_config()
    snapshot = _compaction_snapshot(config['prompt_template'], metadata.get('params') or {}, model_id)
    try:
        new_summary = await _generate_summary(
            request,
            form_data,
            user,
            model_id,
            models,
            split.compacted,
            split.messages,
            split.summary,
            snapshot['prompt_template'],
            bypass_system_prompt,
            snapshot=snapshot,
            compaction_params=metadata.get('params') or {},
        )
    except Exception as error:
        failure = compaction_error(error, snapshot.get('model'))
        metadata['context_compaction_failed'] = failure.detail
        raise failure from error
    snapshot['completed_at'] = time.time()
    if split.compacted:
        snapshot['compacted_start_id'] = split.compacted[0].get('id')
        snapshot['compacted_end_id'] = split.compacted[-1].get('id')
        snapshot['compacted_message_count'] = len(split.compacted)
    metadata['last_compaction'] = snapshot

    chat_id = metadata.get('chat_id')
    checkpoint = split.messages[0]
    checkpoint_message_id = checkpoint.get('id') or metadata.get('user_message_id') or metadata.get('message_id')
    snapshot['checkpoint_message_id'] = checkpoint_message_id
    # Usage reported up to the reply before this turn was counted before the summary.
    reply_id = (metadata.get('user_message') or {}).get('parentId')
    # Only whole-turn user boundaries correspond to persisted chat checkpoints.
    checkpoint_meta = None
    if checkpoint.get('role') == 'user' and is_saved_chat_id(chat_id) and checkpoint_message_id:
        checkpoint_meta = await _save_compaction_checkpoint(
            chat_id, checkpoint_message_id, new_summary, snapshot, reply_id
        )

    log.info(
        'Compacted chat context for chat=%s checkpoint=%s response=%s dropped=%d kept=%d summary_chars=%d',
        chat_id,
        checkpoint_message_id,
        metadata.get('message_id'),
        len(split.compacted),
        len(split.messages),
        len(new_summary),
    )

    if chat_id and metadata.get('message_id') and checkpoint.get('role') == 'user':
        from open_webui.socket.main import get_event_emitter

        event_emitter = await get_event_emitter(metadata)
        await event_emitter(
            {
                'type': 'context_compaction',
                'data': {
                    'checkpoint_message_id': checkpoint.get('id'),
                    'context_summary': new_summary,
                    'context_summary_reply_id': reply_id,
                    'context_compactions': (checkpoint_meta or {}).get('contextCompactions'),
                },
            }
        )

    return [*split.system_messages, *split.messages], new_summary, split.compacted


async def apply_summary_checkpoint(messages: list[dict]) -> tuple[list[dict], str | None]:
    if not (await _load_config())['enable']:
        return messages, None

    system_messages = [messages[0]] if messages and messages[0].get('role') == 'system' else []
    messages = messages[1:] if system_messages else messages

    messages, summary = _apply_latest_summary_checkpoint(messages)
    return [*system_messages, *messages], summary


async def compact_chat_branch(request, user, chat: Any, model_id: str, models: dict) -> dict:
    config = await _load_config()
    if not config['enable']:
        return {'ok': True, 'compacted': False, 'reason': 'disabled'}

    chat_data = chat.chat or {}
    history = chat_data.get('history') or {}
    current_id = getattr(chat, 'current_message_id', None) or history.get('currentId')
    if not current_id:
        current_id = chat_data.get('currentId') or chat_data.get('branchPointMessageId')
    if not current_id and isinstance(chat_data.get('messages'), list) and chat_data['messages']:
        current_id = chat_data['messages'][-1].get('id')
    if not current_id:
        return {'ok': True, 'compacted': False, 'reason': 'empty'}

    messages_map = await Chats.get_messages_map_by_chat_id(chat.id)
    if not messages_map:
        messages_map = history.get('messages') or {}

    # A summary on an empty reply would be left out of the next request along with the reply.
    while current_id and is_empty_reply(messages_map.get(current_id) or {}):
        current_id = messages_map[current_id].get('parentId')
    if not current_id:
        return {'ok': True, 'compacted': False, 'reason': 'empty'}

    history, summary = _apply_latest_summary_checkpoint(get_message_list(messages_map, current_id))
    boundary = _find_compaction_boundary(history, config['retention_percentage'])
    if boundary <= 0 or boundary >= len(history):
        return {'ok': True, 'compacted': False, 'reason': 'too_short'}

    compacted, messages = history[:boundary], history[boundary:]
    checkpoint = messages[0]
    checkpoint_id = checkpoint.get('id')
    if not checkpoint_id:
        return {'ok': True, 'compacted': False, 'reason': 'too_short'}

    snapshot = _compaction_snapshot(config['prompt_template'], chat_data.get('params') or {}, model_id)
    try:
        new_summary = await _generate_summary(
            request,
            None,
            user,
            model_id,
            models,
            compacted,
            messages,
            summary,
            snapshot['prompt_template'],
            snapshot=snapshot,
            compaction_params=chat_data.get('params') or {},
        )
    except Exception as error:
        raise compaction_error(error, snapshot.get('model')) from error
    snapshot['completed_at'] = time.time()
    snapshot['compacted_start_id'] = compacted[0].get('id')
    snapshot['compacted_end_id'] = compacted[-1].get('id')
    snapshot['compacted_message_count'] = len(compacted)
    await _save_compaction_checkpoint(chat.id, checkpoint_id, new_summary, snapshot)

    return {
        'ok': True,
        'compacted': True,
        'dropped_messages': len(compacted),
        'kept_messages': len(messages),
        'summary_chars': len(new_summary),
    }


async def _load_config() -> dict:
    values = await Config.get_many(
        'chat.context_compaction.enable',
        'chat.context_compaction.token_threshold',
        'chat.context_compaction.token_cap',
        'chat.context_compaction.retention_percentage',
        'chat.context_compaction.prompt_template',
    )
    token_threshold = _parse_positive_int(values.get('chat.context_compaction.token_threshold')) or 80000
    return {
        'enable': bool(values.get('chat.context_compaction.enable', False)),
        'token_threshold': token_threshold,
        'token_cap': _parse_positive_int(values.get('chat.context_compaction.token_cap')) or token_threshold,
        'retention_percentage': _clamp_retention_percentage(values.get('chat.context_compaction.retention_percentage')),
        'prompt_template': values.get('chat.context_compaction.prompt_template', '') or '',
    }


def _compaction_snapshot(global_template: str, params: dict, model_id: str) -> dict:
    custom = params.get('compact_prompt_template')
    custom = custom if isinstance(custom, str) and custom.strip() else ''
    return {
        'id': str(uuid.uuid4()),
        'prompt_source': 'chat' if custom else 'global' if global_template.strip() else 'default',
        'prompt_template': _resolve_prompt_template(global_template, params).strip()
        or DEFAULT_CONTEXT_COMPACTION_PROMPT,
        'model': model_id,
        'started_at': time.time(),
    }


async def _save_compaction_checkpoint(
    chat_id: str, message_id: str, summary: str, snapshot: dict, reply_id: str | None = None
):
    # Preserve every future run even when the same checkpoint is summarized again.
    messages = await Chats.get_messages_map_by_chat_id(chat_id) or {}
    message = messages.get(message_id) or {}
    meta = dict(message.get('meta') or {})
    records = list(meta.get('contextCompactions') or [])
    previous = _get_context_summary_from_message(message)
    if previous and not records:
        records.append({'summary': previous})  # legacy, explicitly lacks a prompt snapshot
    snapshot = {**snapshot, 'checkpoint_message_id': message_id}
    records.append({'summary': summary, 'compaction': dict(snapshot)})
    meta['contextCompactions'] = records
    await Chats.upsert_message_to_chat_by_id_and_message_id(
        chat_id, message_id, {'contextSummary': summary, 'contextSummaryReplyId': reply_id, 'meta': meta}, touch=False
    )
    return meta


def _resolve_prompt_template(global_template: str, params: dict) -> str:
    custom = params.get('compact_prompt_template')
    if not isinstance(custom, str) or not custom.strip():
        return global_template

    template = custom.strip()
    # Simple instructions must still receive the history, including earlier summaries.
    if '{{PREVIOUS_SUMMARY}}' not in template:
        template += '\n\n### Previous Summary:\n{{PREVIOUS_SUMMARY}}'
    if '{{COMPACTED_MESSAGES}}' not in template and '{{MESSAGES}}' not in template:
        template += '\n\n### Messages Being Compacted:\n{{COMPACTED_MESSAGES}}'
    if '{{RECENT_MESSAGES}}' not in template and '{{MESSAGES}}' not in template:
        template += '\n\n### Recent Messages Kept In Context:\n{{RECENT_MESSAGES}}'
    return template


def _parse_positive_int(value: Any) -> int | None:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _clamp_retention_percentage(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = 40
    return min(50, max(10, parsed))


def _resolve_token_threshold(global_threshold: int, global_cap: int, metadata: dict) -> int:
    configured_threshold = _parse_positive_int((metadata.get('params') or {}).get('compact_token_threshold'))
    return min(configured_threshold or global_threshold, global_cap)


def _usage_token_count(usage: dict) -> int:
    if usage.get('context_tokens') is not None:
        return int(usage['context_tokens'])
    prompt_tokens = int(usage.get('prompt_tokens') or usage.get('prompt_eval_count') or 0)
    if not prompt_tokens and (usage.get('prompt_n') is not None or usage.get('cache_n') is not None):
        prompt_tokens = int(usage.get('prompt_n') or 0) + int(usage.get('cache_n') or 0)
    if not prompt_tokens:
        prompt_tokens = int(usage.get('input_tokens') or 0)

    completion_tokens = int(
        usage.get('completion_tokens')
        or usage.get('output_tokens')
        or usage.get('eval_count')
        or usage.get('predicted_n')
        or 0
    )
    return prompt_tokens + completion_tokens


async def get_chat_context_usage(chat: Any, model_id: str | None = None) -> dict | None:
    config = await _load_config()
    if not config['enable']:
        return None

    chat_data = chat.chat or {}
    history = chat_data.get('history') or {}
    current_id = getattr(chat, 'current_message_id', None) or history.get('currentId')
    if not current_id:
        current_id = chat_data.get('currentId') or chat_data.get('branchPointMessageId')
    if not current_id and isinstance(chat_data.get('messages'), list) and chat_data['messages']:
        current_id = chat_data['messages'][-1].get('id')

    # A chat created for an upload has no messages yet; its threshold is still needed.
    messages_map = await Chats.get_messages_map_by_chat_id(chat.id)
    messages = get_message_list(messages_map or history.get('messages') or {}, current_id)

    params = ((chat.chat or {}).get('params') or {}).copy()
    if params.get('compact_token_threshold') is None:
        selected_models = chat_data.get('models') or []
        selected_model = model_id or next((value for value in selected_models if value), None)
        model_info = await Models.get_model_by_id(selected_model) if selected_model else None
        model_params = model_info.params.model_dump() if model_info and model_info.params else {}
        defaults = await Config.get('models.default_params', {}) or {}
        params['compact_token_threshold'] = model_params.get('compact_token_threshold')
        if params['compact_token_threshold'] is None:
            params['compact_token_threshold'] = defaults.get('compact_token_threshold')
    threshold = _resolve_token_threshold(config['token_threshold'], config['token_cap'], {'params': params})
    compaction_count = len(_compaction_history(messages))
    messages, summary = _apply_latest_summary_checkpoint(messages)
    return {
        **_build_context_usage(_estimate_request_tokens(messages, '', summary), threshold),
        'token_cap': config['token_cap'],
        'compaction_summary': summary,
        'current_message_id': current_id,
        'compaction_count': compaction_count,
        'context_turns': sum(message.get('role') == 'user' for message in messages),
        'context_messages': len(messages),
        'context_first_message_id': messages[0].get('id') if messages else None,
        'retention_percentage': config.get('retention_percentage', 40),
    }


def _compaction_history(messages: list[dict]) -> list[dict]:
    """Saved evidence on one branch, not an exact historical audit log."""
    events = []
    checkpoints = {value for message in messages if (value := _get_context_summary_from_message(message))}
    seen = set()
    for message in messages:
        saved = (message.get('meta') or {}).get('contextCompactions') or []
        checkpoint_summary = _get_context_summary_from_message(message)
        if not saved and checkpoint_summary:
            saved = [{'summary': checkpoint_summary}]
        for index, record in enumerate(saved):
            summary = record.get('summary')
            if not isinstance(summary, str) or not summary.strip():
                continue
            snapshot = record.get('compaction') or {}
            event_id = snapshot.get('id') or f'checkpoint:{message.get("id")}:{index}'
            seen.add(event_id)
            checkpoints.add(summary)
            events.append(
                {
                    'id': event_id,
                    'message_id': message.get('id'),
                    'kind': 'checkpoint',
                    'summary': summary,
                    'summary_chars': len(summary),
                    'timestamp': snapshot.get('completed_at') or message.get('timestamp'),
                    'timestamp_is_boundary': not bool(snapshot.get('completed_at')),
                    'compaction': snapshot or None,
                }
            )
        for index, item in enumerate(message.get('output') or []):
            if item.get('type') != 'open_webui:context_compaction' or not item.get('summary'):
                continue
            if item.get('status') in {'failed', 'in_progress'}:
                continue
            # Automatic completion is displayed again on the response. It is the
            # same event as the saved checkpoint, not another compaction.
            snapshot = item.get('compaction') or {}
            if snapshot.get('id') in seen or (not item.get('call_id') and item['summary'] in checkpoints):
                continue
            event_id = snapshot.get('id') or item.get('id') or f'output:{message.get("id")}:{index}'
            seen.add(event_id)
            events.append(
                {
                    'id': event_id,
                    'message_id': message.get('id'),
                    'kind': 'tool_loop' if item.get('call_id') else 'automatic',
                    'summary': item['summary'],
                    'summary_chars': len(item['summary']),
                    'timestamp': snapshot.get('completed_at') or message.get('timestamp'),
                    'timestamp_is_boundary': not bool(snapshot.get('completed_at')),
                    'compaction': snapshot or None,
                }
            )
    return events


async def get_chat_compaction_details(chat: Any, current_id: str | None = None) -> dict:
    config = await _load_config()
    data = chat.chat or {}
    history = data.get('history') or {}
    messages_map = await Chats.get_messages_map_by_chat_id(chat.id) or history.get('messages') or {}
    current_id = current_id or getattr(chat, 'current_message_id', None) or history.get('currentId')
    if current_id and current_id not in messages_map:
        raise ValueError('Unknown chat branch')
    messages = get_message_list(messages_map, current_id)
    custom = (data.get('params') or {}).get('compact_prompt_template')
    custom = custom if isinstance(custom, str) and custom.strip() else ''
    configured = config['prompt_template']
    prompt = _resolve_prompt_template(configured, {'compact_prompt_template': custom})
    events = _compaction_history(messages)
    return {
        'current_message_id': current_id,
        'events': events,
        'count': len(events),
        'prompt': {
            'source': 'chat' if custom else 'global' if configured.strip() else 'default',
            'template': prompt.strip() or DEFAULT_CONTEXT_COMPACTION_PROMPT,
            'historical_snapshots_available': any(event.get('compaction') for event in events),
        },
    }


def _build_context_usage(tokens: int, threshold: int) -> dict:
    return {
        'tokens': tokens,
        'estimated_tokens': tokens,
        'threshold': threshold,
        'percent': round((tokens / threshold) * 100) if threshold > 0 else 0,
        'source': 'estimated',
    }


def estimate_context_breakdown(form_data: dict, summary: str | None, model_system: str | None = None) -> dict:
    """Estimated tokens of the request parts that are not conversation.

    model_system is the model's own system prompt, which provider routes add after this runs.
    """
    system_message = get_system_message(form_data.get('messages', []))
    system_tokens = _estimate_tokens(get_content_from_message(system_message) or '') if system_message else 0
    # The summary rides in the system message as its last block.
    summary_tokens = _estimate_tokens(f'[CONVERSATION SUMMARY]\n{summary}') if summary else 0
    return {
        'system': max(0, system_tokens - summary_tokens) + _estimate_tokens(model_system or ''),
        'summary': summary_tokens,
        'tools': _estimate_tokens(form_data.get('tools')),
    }


def _get_context_summary_from_message(message: dict) -> str | None:
    value = message.get('contextSummary') or message.get('context_summary')
    return value if isinstance(value, str) and value.strip() else None


def _apply_latest_summary_checkpoint(messages: list[dict]) -> tuple[list[dict], str | None]:
    for idx in range(len(messages) - 1, -1, -1):
        message = messages[idx]
        if value := _get_context_summary_from_message(message):
            # Rerun without the summary so a tool-loop reply keeps its mid-turn trim.
            if message.get('output'):
                [trimmed_message], _ = _apply_latest_summary_checkpoint(
                    [{**message, 'contextSummary': None, 'context_summary': None}]
                )
                message = {**message, 'output': trimmed_message['output']}
            # A reply compacted on demand, and replies counted before the summary, carry the replaced history's usage.
            messages = [message, *messages[idx + 1 :]]
            idx = next(
                (
                    position
                    for position, earlier_message in enumerate(messages)
                    if earlier_message.get('id') == message.get('contextSummaryReplyId')
                ),
                0,
            )
            return [
                {key: item for key, item in earlier_message.items() if key != 'usage'}
                for earlier_message in messages[: idx + 1]
            ] + messages[idx + 1 :], value

        marker = next(
            (
                item
                for item in reversed(message.get('output') or [])
                if item.get('type') == 'open_webui:context_compaction' and item.get('call_id') and item.get('summary')
            ),
            None,
        )
        if not marker:
            continue

        # A tool-loop checkpoint can retain output from an earlier reply.
        for cut_idx in range(idx, -1, -1):
            output = messages[cut_idx].get('output') or []
            start = next(
                (
                    position
                    for position, item in enumerate(output)
                    if item.get('type') == 'function_call' and item.get('call_id') == marker['call_id']
                ),
                None,
            )
            if start is None:
                # A summary saved inside the retained rounds was written after this marker.
                if cut_idx < idx and _get_context_summary_from_message(messages[cut_idx]):
                    break
            else:
                while start and output[start - 1].get('type') != 'function_call_output':
                    start -= 1
                # No model call answered after the compaction, so this usage predates it.
                if message['output'][-1] is marker:
                    messages = [
                        {key: value for key, value in earlier_message.items() if key != 'usage'}
                        for earlier_message in messages[: idx + 1]
                    ] + messages[idx + 1 :]
                return [
                    *messages[max(0, cut_idx - 1) : cut_idx],
                    {
                        **messages[cut_idx],
                        'output': [
                            item for item in output[start:] if item.get('type') != 'open_webui:context_compaction'
                        ],
                    },
                    *messages[cut_idx + 1 :],
                ], marker['summary']

    return messages, None


def _estimate_request_tokens(messages: list[dict], system_prompt: str, summary: str | None) -> int:
    """Tokens a request with these messages takes, counted from the latest reply that reports its usage."""
    # A saved boundary retains replies made BEFORE the summary was created.
    # Those replies' usage includes the discarded context too.
    completed_at = max(
        (
            float((record.get('compaction') or {}).get('completed_at') or 0)
            for message in messages
            for record in [
                *((message.get('meta') or {}).get('contextCompactions') or []),
                *[
                    item
                    for item in message.get('output') or []
                    if item.get('type') == 'open_webui:context_compaction'
                    and item.get('status') not in ('in_progress', 'failed')
                ],
            ]
        ),
        default=0,
    )
    for idx in range(len(messages) - 1, -1, -1):
        # A whole-message checkpoint was saved after this reply's usage report.
        # That usage describes the context before compaction, so estimate the summary instead.
        if _get_context_summary_from_message(messages[idx]):
            break
        prepared_at = ((messages[idx].get('meta') or {}).get('request_context') or {}).get('prepared_at')
        if completed_at and (not prepared_at or prepared_at <= completed_at):
            continue
        if tokens := _reported_tokens(messages[idx]):
            return tokens + _estimate_messages_tokens(messages[idx + 1 :])
    return _estimate_tokens(system_prompt) + _estimate_tokens(summary or '') + _estimate_messages_tokens(messages)


def _reported_tokens(message: dict) -> int:
    """Tokens the provider reported for this reply, or 0 when it reported none."""
    usage = message.get('usage') or (message.get('info') or {}).get('usage')
    if not isinstance(usage, dict) or not (tokens := _usage_token_count(usage)):
        return 0
    # Tool results that end the reply came back after the report, e.g. ones too long for the model to answer.
    outputs = takewhile(lambda item: item.get('type') == 'function_call_output', reversed(message.get('output') or []))
    return tokens + _estimate_output_tokens(list(outputs))


def _find_compaction_boundary(messages: list[dict], retention_percentage: int = 40) -> int:
    retention_percentage = _clamp_retention_percentage(retention_percentage)
    keep_count = max(2, len(messages) * retention_percentage // 100)
    target = max(1, len(messages) - keep_count)
    if any(message.get('role') == 'tool' for message in messages):
        # Keep each call/result batch and its following image messages together.
        boundaries = [
            idx
            for idx, message in enumerate(messages)
            if message.get('role') == 'assistant' and message.get('tool_calls')
        ][1:]
    else:
        boundaries = [idx for idx, message in enumerate(messages) if message.get('role') == 'user'][1:]
        # The first later user turn stays a valid boundary even inside the retained share.
        target = max(target, min(boundaries, default=0))
    return next((idx for idx in reversed(boundaries) if idx <= target), 0)


async def _generate_summary(
    request,
    form_data: dict | None,
    user,
    model_id: str,
    models: dict,
    compacted: list[dict],
    messages: list[dict],
    summary: str | None,
    summary_prompt_template: str,
    bypass_system_prompt: bool = False,
    snapshot: dict | None = None,
    compaction_params: dict | None = None,
) -> str:
    from open_webui.utils.chat import generate_chat_completion
    from open_webui.utils.models import add_tether_model

    models = await add_tether_model(request, user, model_id, models)

    task_config = await Config.get_many(
        'system_model.params',
        'chat.context_compaction.model',
    )
    compaction_params = compaction_params or {}
    override_model = compaction_params.get('compact_model')
    if override_model:
        models = await add_tether_model(request, user, override_model, models)
        if override_model not in models:
            raise ValueError('The selected chat compaction model is unavailable')
    context_compaction_model = override_model or task_config.get('chat.context_compaction.model')
    compaction_model_id = context_compaction_model if context_compaction_model in models else model_id
    if compaction_model_id not in models:
        raise ValueError('No available model for context compaction')
    if snapshot is not None:
        snapshot['model'] = compaction_model_id

    summary_prompt_template = summary_prompt_template.strip() or DEFAULT_CONTEXT_COMPACTION_PROMPT
    boundary_prefix = _message_prefix(messages[0])
    has_unique_prefix = (
        boundary_prefix and sum(_message_prefix(message) == boundary_prefix for message in [*compacted, *messages]) == 1
    )
    # The text-only prompt formatter otherwise omits tool names and arguments.
    compacted, messages = list(compacted), list(messages)
    for group in (compacted, messages):
        for idx, message in enumerate(group):
            # Saved replies keep their tool calls as output items.
            tool_calls = message.get('tool_calls') or [
                call for m in convert_output_to_messages(message.get('output')) for call in m.get('tool_calls', [])
            ]
            if tool_calls:
                group[idx] = {
                    **message,
                    'content': f'{get_content_from_message(message) or ""}\n[TOOL CALLS] {JSONCodec.dumps(tool_calls)}',
                }

    async def render_prompt(template: str) -> str:
        all_messages = [*compacted, *messages]
        prompt = replace_prompt_variable(template, get_last_user_message(all_messages) or '')
        prompt = replace_messages_variable(prompt, all_messages)
        prompt = replace_messages_variable(prompt, compacted, 'COMPACTED_MESSAGES')
        prompt = replace_messages_variable(prompt, messages, 'RECENT_MESSAGES')
        prompt = prompt_variables_template(prompt, {'{{PREVIOUS_SUMMARY}}': summary or ''})
        return await prompt_template(prompt, user)

    system_model_params = task_config.get('system_model.params') or {}
    if not isinstance(system_model_params, dict):
        system_model_params = {}
    system_model_params = {
        key: value for key, value in system_model_params.items() if value is not None and value != ''
    }
    task_model_params = copy.deepcopy(system_model_params)

    def prepare_payload(payload: dict) -> dict:
        payload = apply_params_to_form_data(payload, models[compaction_model_id], copy.deepcopy(task_model_params))
        overrides = compaction_params.get('compact_model_params') or {}
        if not isinstance(overrides, dict):
            raise ValueError('Compaction model parameters must be an object')
        overrides = {key: value for key, value in overrides.items() if value is not None and value != ''}
        custom = apply_params_to_form_data(
            {'model': compaction_model_id}, models[compaction_model_id], copy.deepcopy(overrides)
        )
        for key in ('model', 'messages', 'metadata', 'stream', 'tools', 'params', 'previous_response_id'):
            custom.pop(key, None)
        if 'options' in custom:
            payload['options'] = {**(payload.get('options') or {}), **custom.pop('options')}
        payload.update(custom)
        # A summarizer never streams into the live reply or executes its tools,
        # even when a shared task/custom parameter requests those behaviors.
        payload['stream'] = False
        payload['metadata'] = metadata
        if payload.get('tools'):
            payload['tool_choice'] = 'none'
        return payload

    metadata = {
        'task': 'context_compaction',
    }
    # Dispatch merges request.state.metadata into the payload. Isolate that state
    # so task output cannot inherit the visible reply's socket/message routing.
    request = copy.copy(request)
    if hasattr(request, 'scope'):
        request.scope = {**request.scope, 'state': {**request.scope.get('state', {}), 'metadata': metadata}}
        request.__dict__.pop('_state', None)
    else:
        request.state = copy.copy(request.state)
        request.state.metadata = metadata

    # Replaying the chat request unchanged lets the provider read the history from its prompt cache.
    # A repeated or transformed boundary cannot safely identify the history to discard.
    if (
        form_data
        and compaction_model_id == model_id
        and has_unique_prefix
        and sum(_message_prefix(message) == boundary_prefix for message in form_data['messages']) == 1
    ):
        prompt = await render_prompt(
            prompt_variables_template(
                summary_prompt_template,
                {
                    '{{COMPACTED_MESSAGES}}': (
                        'Every non-system message above before (excluding) the message beginning with '
                        f'"{boundary_prefix}".'
                    ),
                    '{{RECENT_MESSAGES}}': (
                        f'The message above beginning with "{boundary_prefix}" and every message after it.'
                    ),
                },
            )
        )
        payload = {
            'model': compaction_model_id,
            'messages': [*copy.deepcopy(form_data['messages']), {'role': 'user', 'content': prompt}],
            'stream': False,
            'metadata': metadata,
        }
        if form_data.get('tools'):
            payload['tools'] = copy.deepcopy(form_data['tools'])
            payload['tool_choice'] = 'none'
        response = await generate_chat_completion(
            request,
            form_data=prepare_payload(payload),
            user=user,
            bypass_system_prompt=bypass_system_prompt,
        )
        text = _response_text(response).strip()
        if text:
            if snapshot is not None:
                snapshot['method'] = 'cached_history'
            return text
        # Pause for user action; do not silently issue another summarization call.
        raise ValueError('Context compaction returned no usable summary; original context retained')

    prompt = await render_prompt(summary_prompt_template)
    payload = {
        'model': compaction_model_id,
        'messages': [{'role': 'user', 'content': prompt}],
        'stream': False,
        'metadata': metadata,
    }

    payload = prepare_payload(payload)
    response = await generate_chat_completion(request, form_data=payload, user=user)
    text = _response_text(response).strip()
    if text:
        if snapshot is not None:
            snapshot['method'] = 'summary_prompt'
        return text

    # An API error or empty response is not a usable summary. Truncating the
    # previous summary and message snippets to 4000 chars silently loses history.
    # Let the caller retain the original context and show a failed compaction.
    raise ValueError('Context compaction returned no usable summary; original context retained')


def _message_prefix(message: dict) -> str:
    content = get_content_from_message(message) or ' '.join(
        f'{tool_call["function"]["name"]}({tool_call["function"]["arguments"]})'
        for tool_call in message.get('tool_calls') or []
    )
    return content.strip()[:200]


def _response_text(response: Any) -> str:
    if isinstance(response, list) and len(response) == 1:
        response = response[0]

    if isinstance(response, JSONResponse):
        status = response.status_code
        try:
            response = JSONCodec.loads(response.body.decode('utf-8', 'replace'))
        except Exception:
            if status >= 400:
                raise HTTPException(status_code=status, detail='Provider error')
            return ''
        if status >= 400:
            raise HTTPException(status_code=status, detail=response)

    if not isinstance(response, dict):
        return ''
    if response.get('error') or response.get('detail'):
        raise HTTPException(status_code=502, detail=response)

    choices = response.get('choices') or []
    if choices:
        message = choices[0].get('message') or {}
        if message.get('refusal') or choices[0].get('finish_reason') in ('content_filter', 'length'):
            raise ValueError('Context compaction was refused or incomplete; original context retained')
        if message.get('tool_calls'):
            return ''
        # Thinking alone is not a final summary.
        text = message.get('content') or ''
        if isinstance(text, list):
            if any(part.get('type') == 'refusal' for part in text if isinstance(part, dict)):
                raise ValueError('Context compaction was refused; original context retained')
            text = '\n'.join(part.get('text', '') for part in text if isinstance(part, dict))
        return _validate_summary_text(text)

    if response.get('status') == 'incomplete':
        raise ValueError('Context compaction was incomplete; original context retained')
    parts = []
    for item in response.get('output') or []:
        if item.get('type') != 'message':
            continue
        for content in item.get('content') or []:
            if isinstance(content, dict):
                if content.get('type') == 'refusal':
                    raise ValueError('Context compaction was refused; original context retained')
                parts.append(content.get('text') or content.get('content') or '')
    return _validate_summary_text('\n'.join(part for part in parts if part))


def _validate_summary_text(text: str) -> str:
    # Only reject a standalone provider refusal, never words quoted in a summary.
    normalized = ' '.join(text.strip().lower().replace('’', "'").split()).rstrip('.。!！')
    if normalized in {
        "sorry, i can't respond to this question",
        "i'm sorry, i can't respond to this question",
        'i cannot respond to this question',
        "sorry, i can't assist with that",
        "i'm sorry, i can't help with that",
        '抱歉，我无法回答这个问题',
    }:
        raise ValueError('Context compaction returned a refusal instead of a summary; original context retained')
    return text


def _estimate_messages_tokens(messages: list[dict]) -> int:
    total = 0
    for message in messages:
        total += 4
        content = message.get('content')
        if isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    total += _estimate_tokens(item)
                elif item.get('type') in {'image', 'image_url'}:
                    total += 1000
                else:
                    total += _estimate_tokens(item.get('text') or item.get('content') or item)
        else:
            total += _estimate_tokens(content)

        # Compaction markers are UI/checkpoint metadata, never model context.
        output = message.get('output')
        if isinstance(output, list):
            output = [item for item in output if item.get('type') != 'open_webui:context_compaction']
        total += _estimate_tokens(output or None)
        total += _estimate_tokens(message.get('tool_calls'))
        files = message.get('files')
        if files:
            # Inline data is not part of the file tags sent to the model.
            total += _estimate_tokens(BASE64_DATA_URI_RE.sub('', JSONCodec.dumps(files, ensure_ascii=False)))
    return total


def _estimate_output_tokens(output: list | None) -> int:
    return _estimate_tokens(
        [
            {key: value for key, value in item.items() if key not in OUTPUT_METADATA_KEYS}
            if isinstance(item, dict)
            else item
            for item in output or []
        ]
        or None
    )


def _estimate_tokens(value: Any) -> int:
    if value is None:
        return 0

    if not isinstance(value, str):
        try:
            value = JSONCodec.dumps(value, ensure_ascii=False)
        except Exception:
            value = str(value)

    if not value:
        return 0

    return max(1, len(value) // 4)
