"""Explicit confirmation for destructive operations involving important chats."""

from urllib.parse import unquote

from fastapi import HTTPException

IMPORTANT_CHAT_DELETE_PHRASE = '删除重要聊天'
IMPORTANT_CHAT_CONFIRM_HEADER = 'X-Chat-Delete-Confirmation'


def require_important_chat_confirmation(request, chats: list[dict]) -> None:
    confirmation = unquote(request.headers.get(IMPORTANT_CHAT_CONFIRM_HEADER, ''))
    if chats and confirmation != IMPORTANT_CHAT_DELETE_PHRASE:
        raise HTTPException(
            status_code=409,
            detail={
                'code': 'important_chat_confirmation_required',
                'message': '此操作会删除重要聊天。请输入验证文字后继续。',
                'phrase': IMPORTANT_CHAT_DELETE_PHRASE,
                'chats': [{'id': chat['id'], 'title': chat['title']} for chat in chats],
            },
        )
