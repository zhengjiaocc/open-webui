"""Exercise content-free accounting without contacting a model or loading chat data."""

import ast
import copy
import logging
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1] / 'open_webui'


class RequestHistoryTests(unittest.TestCase):
    def setUp(self):
        self.ns = {'time': time, 'ORIGIN_KEY': '_open_webui_history_turn'}
        source = ast.parse((ROOT / 'utils/request_history.py').read_text(encoding='utf-8'))
        nodes = [node for node in source.body if isinstance(node, ast.FunctionDef)]
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'request_history', 'exec'), self.ns)

    def test_real_payload_count_and_origins_survive_tool_followups(self):
        metadata = {
            'message_id': 'reply',
            'user_message_id': 'new',
            'context_summary': 'PRIVATE',
            'last_compaction': {'id': 'run'},
        }
        messages = [
            {'role': 'system', 'content': 'PRIVATE'},
            {'id': 'old', 'role': 'user', 'content': 'PRIVATE'},
            {'role': 'assistant', 'tool_calls': [{'id': 'call'}]},
            {'role': 'tool', 'content': 'PRIVATE'},
            {'id': 'new', 'role': 'user', 'content': 'PRIVATE'},
        ]
        self.ns['mark_history_turns'](messages, metadata)
        replay = copy.deepcopy(messages)
        payload = {'messages': messages, 'tools': [{'name': 'PRIVATE'}]}
        origins = self.ns['consume_history_origins'](payload)
        self.assertEqual(origins, {'history_turns': 1, 'history_messages': 2, 'current_messages': 1})
        self.assertEqual(messages, replay)
        self.assertFalse(any(self.ns['ORIGIN_KEY'] in message for message in payload['messages']))
        snapshot = self.ns['build_request_history'](payload, metadata, origins, 'chat')
        self.assertEqual(snapshot['api_messages'], 5)
        self.assertTrue(snapshot['has_summary'])
        self.assertTrue(snapshot['compacted'])
        self.assertEqual(snapshot['roles']['tool'], 1)
        self.assertNotIn('PRIVATE', str(snapshot))
        metadata['request_history_state']['index'] = 1
        followup = {'messages': [*messages[1:], {'role': 'assistant'}, {'role': 'tool'}]}
        snapshot = self.ns['build_request_history'](
            followup, metadata, self.ns['consume_history_origins'](followup), 'chat'
        )
        self.assertEqual(snapshot['request_index'], 2)
        self.assertEqual(snapshot['history_turns'], 1)
        self.assertEqual(snapshot['api_messages'], 6)

    def test_compacted_history_deduplicates_current_input_and_ignores_synthetic_user_items(self):
        metadata = {'message_id': 'reply', 'user_message_id': 'new'}
        messages = [{'id': 'old', 'role': 'user'}, {'id': 'kept', 'role': 'user'}, {'id': 'new', 'role': 'user'}]
        self.ns['mark_history_turns'](messages, metadata)
        payload = {'messages': [*messages[1:], messages[-1], {'role': 'user', 'content': 'tool image'}]}
        self.assertEqual(
            self.ns['consume_history_origins'](payload),
            {'history_turns': 1, 'history_messages': 1, 'current_messages': 1},
        )

    def test_ollama_conversion_preserves_origins_until_provider_boundary(self):
        source = ast.parse((ROOT / 'utils/payload.py').read_text(encoding='utf-8'))
        node = next(
            node
            for node in source.body
            if isinstance(node, ast.FunctionDef) and node.name == 'convert_chat_completions_messages_to_ollama'
        )
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'payload', 'exec'), self.ns)
        metadata = {'message_id': 'a', 'user_message_id': 'u'}
        messages = [{'id': 'u', 'role': 'user', 'content': 'synthetic'}]
        self.ns['mark_history_turns'](messages, metadata)
        payload = {'messages': self.ns['convert_chat_completions_messages_to_ollama'](messages)}
        self.assertEqual(self.ns['consume_history_origins'](payload)['current_messages'], 1)

    def test_structured_assistant_expansion_counts_one_original_reply(self):
        source = ast.parse((ROOT / 'utils/middleware.py').read_text(encoding='utf-8'))
        function = next(
            node
            for node in source.body
            if isinstance(node, ast.FunctionDef) and node.name == 'process_messages_with_output'
        )
        self.ns['convert_output_to_messages'] = lambda *args, **kwargs: [
            {'role': 'assistant', 'tool_calls': [{'id': 'call'}]},
            {'role': 'tool', 'content': 'synthetic result'},
            {'role': 'user', 'content': 'synthetic tool image'},
            {'role': 'assistant', 'content': 'synthetic answer'},
        ]
        exec(compile(ast.Module(body=[function], type_ignores=[]), 'middleware', 'exec'), self.ns)
        messages = [
            {'id': 'old', 'role': 'user', 'content': 'question'},
            {'id': 'answer', 'role': 'assistant', 'output': [{'type': 'message'}]},
            {'id': 'new', 'role': 'user', 'content': 'next'},
        ]
        self.ns['mark_history_turns'](messages, {'message_id': 'reply', 'user_message_id': 'new'})
        payload = {'messages': self.ns['process_messages_with_output'](messages)}
        self.assertEqual(
            self.ns['consume_history_origins'](payload),
            {'history_turns': 1, 'history_messages': 2, 'current_messages': 1},
        )
        self.assertEqual(len(payload['messages']), 6)

    def test_responses_counts_input_items_instead_of_instructions(self):
        snapshot = self.ns['build_request_history'](
            {
                'input': [{'role': 'user'}, {'type': 'function_call'}, {'type': 'function_call_output'}],
                'instructions': 'PRIVATE',
            },
            {},
            {'history_turns': 0, 'current_messages': 1},
            'responses',
        )
        self.assertEqual(snapshot['api_messages'], 3)
        self.assertEqual(snapshot['roles']['function_call'], 1)

    def test_provider_hooks_strip_origins_before_conversion_and_report_before_serialization(self):
        source = (ROOT / 'routers/openai.py').read_text(encoding='utf-8')
        source = source[source.index('async def generate_chat_completion(') :]
        self.assertLess(
            source.index('history_origins = consume_history_origins(payload)'),
            source.index('payload = convert_to_responses_payload(payload)'),
        )
        self.assertLess(
            source.index('await report_request_history(payload'), source.index('payload = JSONCodec.dumps(payload)')
        )
        source = (ROOT / 'routers/ollama.py').read_text(encoding='utf-8')
        source = source[source.index('async def generate_chat_completion(') :]
        self.assertLess(source.index('await report_request_history(payload'), source.index("f'{url}/api/chat'"))


class ReportRequestHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_snapshot_is_saved_and_emitted_without_altering_the_request(self):
        source = ast.parse((ROOT / 'utils/request_history.py').read_text(encoding='utf-8'))
        function = next(
            node
            for node in source.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == 'report_request_history'
        )
        for node in ast.walk(function):
            if isinstance(node, ast.Try):
                node.body = [item for item in node.body if not isinstance(item, ast.ImportFrom)]
        saved = {'meta': {'other': 'keep'}, 'content': 'PRIVATE'}

        @asynccontextmanager
        async def edit(chat_id, message_id):
            yield saved

        emit = AsyncMock()
        ns = {
            'Chats': SimpleNamespace(edit_message_output=edit),
            'get_event_emitter': AsyncMock(return_value=emit),
            'is_saved_chat_id': lambda value: value == 'saved',
            'log': logging.getLogger(__name__),
            'time': time,
        }
        functions = [
            node for node in source.body if isinstance(node, ast.FunctionDef) and node.name == 'build_request_history'
        ]
        exec(
            compile(
                ast.fix_missing_locations(ast.Module(body=[*functions, function], type_ignores=[])),
                'request_history',
                'exec',
            ),
            ns,
        )
        body = {'messages': [{'role': 'user', 'content': 'PRIVATE'}]}
        metadata = {'report_request_history': True, 'chat_id': 'saved', 'message_id': 'reply'}
        await ns['report_request_history'](
            body, metadata, {'history_turns': 0, 'history_messages': 0, 'current_messages': 1}, 'chat'
        )
        self.assertEqual(saved['meta']['other'], 'keep')
        self.assertEqual(saved['meta']['request_context']['api_messages'], 1)
        self.assertNotIn('PRIVATE', str(emit.await_args))
        self.assertEqual(emit.await_args.args[0]['type'], 'chat:request_context')
        await ns['report_request_history'](body, metadata, {}, 'chat')
        self.assertEqual(saved['meta']['request_context']['request_index'], 2)
        emit.reset_mock()
        await ns['report_request_history'](body, {**metadata, 'task': 'context_compaction'}, {}, 'chat')
        emit.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
