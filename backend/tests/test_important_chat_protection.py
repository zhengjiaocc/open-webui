"""Regression checks for important-chat confirmation and destructive endpoint ordering."""

import ast
import importlib.util
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import quote

from fastapi import HTTPException
from sqlalchemy import JSON, Boolean, Column, String, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

ROOT = Path(__file__).resolve().parents[1] / 'open_webui'
spec = importlib.util.spec_from_file_location('protection', ROOT / 'utils/chat_protection.py')
protection = importlib.util.module_from_spec(spec)
spec.loader.exec_module(protection)


def load_endpoint(name, namespace):
    source = ast.parse((ROOT / 'routers/chats.py').read_text(encoding='utf-8'))
    function = next(node for node in source.body if isinstance(node, ast.AsyncFunctionDef) and node.name == name)
    function.decorator_list = []
    function.args.defaults = [ast.Constant(None) for _ in function.args.defaults]
    module = ast.Module(
        body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), function],
        type_ignores=[],
    )
    exec(compile(ast.fix_missing_locations(module), 'chats.py', 'exec'), namespace)
    return namespace[name]


class ConfirmationTests(unittest.TestCase):
    def test_exact_phrase_required_only_for_important_chats(self):
        important = [{'id': 'c1', 'title': 'valuable notes'}]
        for value in ['', 'delete', quote('删除重要聊天 ')]:
            with self.assertRaises(HTTPException) as caught:
                protection.require_important_chat_confirmation(
                    SimpleNamespace(headers={protection.IMPORTANT_CHAT_CONFIRM_HEADER: value}), important
                )
            self.assertEqual(caught.exception.status_code, 409)
            self.assertEqual(caught.exception.detail['chats'], important)
        request = SimpleNamespace(headers={protection.IMPORTANT_CHAT_CONFIRM_HEADER: quote('删除重要聊天')})
        protection.require_important_chat_confirmation(request, important)
        protection.require_important_chat_confirmation(SimpleNamespace(headers={}), [])

    def test_folder_guard_precedes_first_mutation_and_applies_to_subtree(self):
        tree = ast.parse((ROOT / 'routers/folders.py').read_text(encoding='utf-8'))
        endpoint = next(
            node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == 'delete_folder_by_id'
        )
        calls = [node for node in ast.walk(endpoint) if isinstance(node, ast.Call)]
        guard = next(
            node
            for node in calls
            if isinstance(node.func, ast.Name) and node.func.id == 'require_important_chat_confirmation'
        )
        mutation = next(
            node
            for node in calls
            if isinstance(node.func, ast.Attribute) and node.func.attr == 'delete_folder_by_id_and_user_id'
        )
        self.assertLess(guard.lineno, mutation.lineno)
        query = next(
            node for node in calls if isinstance(node.func, ast.Attribute) and node.func.attr == 'get_important_chats'
        )
        self.assertTrue(any(key.arg == 'folder_ids' for key in query.keywords))


class EndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_list_preserves_importance_and_new_run_status(self):
        rows = [SimpleNamespace(id=value) for value in ('active', 'waiting', 'idle')]
        chats = SimpleNamespace(get_important_chats=AsyncMock(return_value=[{'id': 'idle'}]))
        messages = SimpleNamespace(get_in_progress_chats=AsyncMock(return_value={'active': False, 'waiting': True}))
        runs = AsyncMock(side_effect=lambda redis, chat_id: chat_id == 'active')
        function = load_endpoint(
            'add_active_state_to_chat_list',
            {
                'Chats': chats,
                'ChatMessages': messages,
                'has_active_runs': runs,
            },
        )
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=None)))
        result = await function(request, rows, db='session')
        self.assertEqual(
            [(row.important, row.active, row.pending_approval) for row in result],
            [
                (False, True, False),
                (False, False, True),
                (True, False, False),
            ],
        )
        messages.get_in_progress_chats.assert_awaited_once_with(['active', 'waiting', 'idle'], db='session')
        self.assertEqual(runs.await_count, 2)

    def setUp(self):
        self.chat = SimpleNamespace(id='c1', user_id='owner')
        self.chats = SimpleNamespace(
            get_chat_by_id=AsyncMock(return_value=self.chat),
            get_important_chats=AsyncMock(return_value=[{'id': 'c1', 'title': 'valuable'}]),
            delete_chat_by_id=AsyncMock(return_value=True),
            delete_chat_by_id_and_user_id=AsyncMock(return_value=True),
            get_internal_chat_ids_by_parent_id=AsyncMock(return_value=[]),
            get_chat_ids_by_user_id=AsyncMock(return_value=['c1']),
            delete_chats_by_user_id=AsyncMock(return_value=True),
            set_chat_important=AsyncMock(return_value=False),
        )
        self.stop = AsyncMock()
        self.namespace = {
            'Chats': self.chats,
            'require_important_chat_confirmation': protection.require_important_chat_confirmation,
            'stop_item_tasks': self.stop,
            'stop_item_runs': self.stop,
            'HTTPException': HTTPException,
            'ENABLE_ADMIN_CHAT_ACCESS': False,
            'status': SimpleNamespace(HTTP_404_NOT_FOUND=404),
            'ERROR_MESSAGES': SimpleNamespace(NOT_FOUND='not found'),
            'publish_event': AsyncMock(),
            'EVENTS': SimpleNamespace(CHAT_DELETED='deleted', CHAT_DELETED_ALL='all-deleted'),
        }
        self.request = SimpleNamespace(headers={}, app=SimpleNamespace(state=SimpleNamespace(redis=None)))
        self.user = SimpleNamespace(id='owner', role='admin')

    async def test_single_delete_blocks_before_task_cancel_and_database_delete(self):
        endpoint = load_endpoint('delete_chat_by_id', self.namespace)
        with self.assertRaises(HTTPException) as caught:
            await endpoint(self.request, 'c1', self.user, None)
        self.assertEqual(caught.exception.status_code, 409)
        self.stop.assert_not_awaited()
        self.chats.delete_chat_by_id.assert_not_awaited()
        self.request.headers = {protection.IMPORTANT_CHAT_CONFIRM_HEADER: quote('删除重要聊天')}
        self.assertTrue(await endpoint(self.request, 'c1', self.user, None))
        self.chats.delete_chat_by_id.assert_awaited_once()

    async def test_delete_all_is_atomic_at_confirmation_boundary(self):
        endpoint = load_endpoint('delete_all_user_chats', self.namespace)
        with self.assertRaises(HTTPException):
            await endpoint(self.request, self.user, None)
        self.stop.assert_not_awaited()
        self.chats.delete_chats_by_user_id.assert_not_awaited()

    async def test_admin_cannot_mark_someone_elses_chat(self):
        endpoint = load_endpoint('set_chat_important', self.namespace)
        with self.assertRaises(HTTPException) as caught:
            await endpoint(self.request, 'foreign-chat', SimpleNamespace(important=True), self.user, None)
        self.assertEqual(caught.exception.status_code, 404)
        self.chats.set_chat_important.assert_awaited_once_with('foreign-chat', 'owner', True, db=None)


class PersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_scopes_metadata_preservation_and_reload(self):
        base = declarative_base()

        class Chat(base):
            __tablename__ = 'chat'
            id = Column(String, primary_key=True)
            user_id = Column(String)
            title = Column(String)
            folder_id = Column(String)
            archived = Column(Boolean, default=False)
            meta = Column(JSON)

        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as connection:
            await connection.run_sync(base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        @asynccontextmanager
        async def context(db):
            yield db

        namespace = {'select': select, 'Chat': Chat, 'get_async_db_context': context}
        tree = ast.parse((ROOT / 'models/chats.py').read_text(encoding='utf-8'))
        names = {'get_important_chats', 'set_chat_important', 'get_chat_importance'}
        nodes = [node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef) and node.name in names]
        module = ast.Module(
            body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), *nodes],
            type_ignores=[],
        )
        exec(compile(ast.fix_missing_locations(module), 'chats.py', 'exec'), namespace)
        try:
            async with sessions() as session:
                session.add_all(
                    [
                        Chat(
                            id='mine',
                            user_id='owner',
                            title='mine',
                            folder_id='folder',
                            archived=True,
                            meta={'folder_priority': 'high'},
                        ),
                        Chat(id='foreign', user_id='other', title='foreign', meta={'important': True}),
                    ]
                )
                await session.commit()
                self.assertFalse(await namespace['set_chat_important'](None, 'foreign', 'owner', False, session))
                self.assertTrue(await namespace['set_chat_important'](None, 'mine', 'owner', True, session))
            async with sessions() as session:
                self.assertEqual(
                    await namespace['get_chat_importance'](None, 'mine', 'owner', session),
                    {'id': 'mine', 'important': True},
                )
                self.assertIsNone(await namespace['get_chat_importance'](None, 'mine', 'other', session))
                self.assertEqual(
                    await namespace['get_important_chats'](None, user_id='owner', folder_ids=['folder'], db=session),
                    [{'id': 'mine', 'title': 'mine'}],
                )
                self.assertEqual(await namespace['get_important_chats'](None, chat_ids=[], db=session), [])
                self.assertEqual((await session.get(Chat, 'mine')).meta['folder_priority'], 'high')
                await namespace['set_chat_important'](None, 'mine', 'owner', False, session)
                self.assertEqual(await namespace['get_important_chats'](None, user_id='owner', db=session), [])
        finally:
            await engine.dispose()


if __name__ == '__main__':
    unittest.main()
