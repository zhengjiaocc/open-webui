"""Content-free counts at the provider boundary; origin markers never leave WebUI."""

import logging
import time

log = logging.getLogger(__name__)
ORIGIN_KEY = '_open_webui_history_turn'


def mark_history_turns(messages: list[dict], metadata: dict) -> None:
    if not metadata.get('message_id') or not metadata.get('user_message_id'):
        return
    metadata['report_request_history'] = True
    metadata.setdefault('request_history_state', {'index': 0})
    for index, message in enumerate(messages):
        if message.get('role') in ('user', 'assistant'):
            message[ORIGIN_KEY] = {
                'id': message.get('id') or f'position:{index}',
                'role': message['role'],
                'current': bool(message.get('id'))
                and message.get('id')
                in (metadata['user_message_id'], metadata.get('message_id'), metadata.get('assistant_message_id')),
            }


def consume_history_origins(payload: dict) -> dict:
    history, current, historical_messages = set(), set(), set()
    # Routers shallow-copy the body. Keep the replay's markers for tool follow-ups.
    messages = [dict(message) for message in payload.get('messages') or []]
    if 'messages' in payload:
        payload['messages'] = messages
    for message in messages:
        origin = message.pop(ORIGIN_KEY, None)
        if isinstance(origin, dict):
            if not origin.get('current'):
                historical_messages.add(origin['id'])
            if origin.get('role') == 'user':
                (current if origin.get('current') else history).add(origin['id'])
    return {
        'history_turns': len(history),
        'history_messages': len(historical_messages),
        'current_messages': len(current),
    }


def build_request_history(payload: dict, metadata: dict, origins: dict, api_format: str) -> dict:
    messages = payload.get('input') if api_format == 'responses' else payload.get('messages')
    messages = messages if isinstance(messages, list) else []
    roles = {}
    for message in messages:
        role = message.get('role') or message.get('type') or 'unknown'
        roles[role] = roles.get(role, 0) + 1
    return {
        **origins,
        'api_messages': len(messages),
        'api_format': api_format,
        'roles': roles,
        'has_summary': bool(metadata.get('context_summary')),
        'compacted': bool(metadata.get('last_compaction')),
        'request_index': int((metadata.get('request_history_state') or {}).get('index') or 0) + 1,
        'prepared_at': time.time(),
    }


async def report_request_history(payload: dict, metadata: dict | None, origins: dict, api_format: str) -> None:
    if not metadata or metadata.get('task') or not metadata.get('report_request_history'):
        return
    # Reporting must not prevent an otherwise valid model request.
    try:
        from open_webui.models.chats import Chats
        from open_webui.socket.main import get_event_emitter
        from open_webui.utils.chat_id import is_saved_chat_id

        snapshot = build_request_history(payload, metadata, origins, api_format)
        metadata.setdefault('request_history_state', {})['index'] = snapshot['request_index']
        if is_saved_chat_id(metadata.get('chat_id')):
            async with Chats.edit_message_output(metadata['chat_id'], metadata['message_id']) as message:
                if message is not None:
                    message['meta'] = {**(message.get('meta') or {}), 'request_context': snapshot}
        emitter = await get_event_emitter(metadata, update_db=False)
        if emitter:
            await emitter({'type': 'chat:request_context', 'data': snapshot})
    except Exception:
        log.warning('Unable to report request history counts', exc_info=True)
