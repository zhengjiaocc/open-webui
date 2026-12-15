"""Refresh-safe manual compaction runs and their saved status."""

import asyncio
import logging
import time
from uuid import uuid4

from open_webui.events import EVENTS, publish_event
from open_webui.models.chats import Chats
from open_webui.runs import create_run, list_run_ids_by_item_id
from open_webui.utils.context_compaction import compact_chat_branch, compaction_error

log = logging.getLogger(__name__)


async def save_manual_compaction(chat_id, run_id, *, expected_status=None, **changes):
    async with Chats._chat_transaction(chat_id) as (_, chat):
        if chat is None:
            return None
        state = (chat.meta or {}).get('manual_compaction') or {}
        if state.get('id') != run_id:
            return state
        if expected_status is not None and state.get('status') != expected_status:
            return state
        state = {**state, **changes}
        chat.meta = {**(chat.meta or {}), 'manual_compaction': state}
        return state


async def get_manual_compaction(redis, chat_id):
    chat = await Chats.get_chat_metadata_by_id(chat_id)
    state = (chat.meta or {}).get('manual_compaction') if chat else None
    if state and state.get('status') == 'in_progress':
        active = await list_run_ids_by_item_id(redis, f'compaction:{chat_id}')
        if state['id'] not in active:
            # A process restart cannot resume a model request. Keep the interruption visible.
            state = await save_manual_compaction(
                chat_id,
                state['id'],
                expected_status='in_progress',
                status='failed',
                completed_at=time.time(),
                error={'code': 'context_compaction_failed', 'reason': 'interrupted'},
            )
    return state


async def run_manual_compaction(request, user, chat, model_id, run_id):
    try:
        result = await compact_chat_branch(request, user, chat, model_id, request.app.state.MODELS)
        await save_manual_compaction(chat.id, run_id, status='completed', completed_at=time.time(), result=result)
    except asyncio.CancelledError:
        await asyncio.shield(
            save_manual_compaction(
                chat.id,
                run_id,
                status='failed',
                completed_at=time.time(),
                error={'code': 'context_compaction_failed', 'reason': 'interrupted'},
            )
        )
        raise
    except Exception as error:
        failure = compaction_error(error, model_id)
        await save_manual_compaction(chat.id, run_id, status='failed', completed_at=time.time(), error=failure.detail)
        return

    if result.get('compacted'):
        try:
            await publish_event(
                request,
                EVENTS.CHAT_COMPACTED,
                actor=user,
                subject_id=chat.id,
                data={'dropped_messages': result.get('dropped_messages')},
            )
        except Exception:
            log.warning('Unable to publish manual compaction completion', exc_info=True)


async def start_manual_compaction(request, user, chat, model_id):
    redis = request.app.state.redis
    item_id = f'compaction:{chat.id}'
    # Serialize starts across tabs and workers, without holding a transaction during generation.
    async with Chats._chat_transaction(chat.id) as (_, saved):
        if saved is None:
            raise ValueError('Chat not found')
        state = (saved.meta or {}).get('manual_compaction') or {}
        if state.get('status') == 'in_progress':
            if state['id'] in await list_run_ids_by_item_id(redis, item_id):
                return state
        run_id = str(uuid4())
        state = {
            'id': run_id,
            'status': 'in_progress',
            'started_at': time.time(),
            'current_message_id': chat.current_message_id,
        }
        saved.meta = {**(saved.meta or {}), 'manual_compaction': state}
        await create_run(redis, run_manual_compaction(request, user, chat, model_id, run_id), id=item_id, run_id=run_id)
    return state
