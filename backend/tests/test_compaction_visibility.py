"""Compaction checkpoints and usage, without a live database or model provider."""

import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock


class CompactionVisibilityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[1] / 'open_webui/utils/context_compaction.py'
        names = {'_get_context_summary_from_message', '_apply_latest_summary_checkpoint', '_estimate_request_tokens'}
        nodes = [
            node
            for node in ast.parse(source.read_text(encoding='utf-8')).body
            if isinstance(node, ast.FunctionDef) and node.name in names
        ]
        self.ns = {
            '_reported_tokens': lambda message: (message.get('usage') or {}).get('tokens', 0),
            '_estimate_tokens': lambda text: len(text),
            '_estimate_messages_tokens': lambda messages: sum(len(message.get('content', '')) for message in messages),
        }
        exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), str(source), 'exec'), self.ns)
        # Keep token expectations readable while testing the checkpoint selection.
        self.ns['_estimate_tokens'] = lambda text: len(text or '')
        self.ns['_estimate_messages_tokens'] = lambda messages: sum(
            len(message.get('content', '')) for message in messages
        )

    def test_completed_display_marker_has_no_tool_boundary(self):
        messages = [
            {'id': 'u', 'role': 'user', 'content': 'kept', 'contextSummary': 'saved'},
            {
                'id': 'a',
                'role': 'assistant',
                'output': [{'type': 'open_webui:context_compaction', 'status': 'completed', 'summary': 'display'}],
            },
        ]
        trimmed, summary = self.ns['_apply_latest_summary_checkpoint'](messages)
        self.assertEqual(summary, 'saved')
        self.assertEqual(trimmed, messages)

    def test_manual_checkpoint_usage_describes_the_old_context(self):
        checkpoint = {'contextSummary': 'sum', 'content': 'recent', 'usage': {'tokens': 90000}}
        estimate = self.ns['_estimate_request_tokens']
        self.assertEqual(estimate([checkpoint], 'system', 'sum'), len('systemsumrecent'))
        self.assertEqual(estimate([checkpoint, {'content': 'next', 'usage': {'tokens': 1200}}], '', 'sum'), 1200)

    async def test_automatic_progress_stays_as_a_completed_summary_and_failure_stays_visible(self):
        source = Path(__file__).resolve().parents[1] / 'open_webui/utils/middleware.py'
        tree = ast.parse(source.read_text(encoding='utf-8'))
        parent = next(
            node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == 'process_chat_payload'
        )
        function = next(
            node for node in parent.body if isinstance(node, ast.AsyncFunctionDef) and node.name == 'compact_history'
        )
        for failure in [False, True]:
            output = []
            events = []

            async def emit():
                events.append([dict(item) for item in output])

            compact = AsyncMock(return_value=([], 'saved summary', [{}]))
            if failure:
                compact.side_effect = RuntimeError('provider failed')
            namespace = {
                'split_messages': AsyncMock(return_value=SimpleNamespace(compacted=[{}])),
                'metadata': {},
                'chat_system_prompt': '',
                'initial_output': output,
                'output_id': lambda prefix: prefix + '-id',
                'emit_initial_output': emit,
                'compact_messages': compact,
                'request': SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(MODELS={}))),
                'user': None,
                'form_data': {'model': 'test'},
            }
            exec(
                compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), str(source), 'exec'),
                namespace,
            )
            if failure:
                with self.assertRaises(RuntimeError):
                    await namespace['compact_history']([], None)
                self.assertEqual(output[0]['status'], 'failed')
            else:
                await namespace['compact_history']([], None)
                self.assertEqual(output[0]['status'], 'completed')
                self.assertEqual(output[0]['summary'], 'saved summary')
                self.assertNotIn('call_id', output[0])
            self.assertEqual(events[0][0]['status'], 'in_progress')

    async def test_server_usage_includes_saved_summary_for_lazily_loaded_chats(self):
        source = Path(__file__).resolve().parents[1] / 'open_webui/utils/context_compaction.py'
        function = next(
            node
            for node in ast.parse(source.read_text(encoding='utf-8')).body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == 'get_chat_context_usage'
        )
        messages = [{'id': 'u', 'role': 'user', 'content': 'kept', 'contextSummary': 'saved summary'}]
        ns = {
            **self.ns,
            '_load_config': AsyncMock(return_value={'enable': True, 'token_threshold': 80000, 'token_cap': 80000}),
            'Chats': SimpleNamespace(get_messages_map_by_chat_id=AsyncMock(return_value={})),
            'get_message_list': lambda mapping, current: messages,
            '_resolve_token_threshold': lambda *args: 80000,
            '_build_context_usage': lambda tokens, threshold: {'tokens': tokens, 'threshold': threshold},
            'Any': object,
        }
        exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), str(source), 'exec'), ns)
        result = await ns['get_chat_context_usage'](SimpleNamespace(id='chat', current_message_id='u', chat={}))
        self.assertEqual(result['compaction_summary'], 'saved summary')
        self.assertEqual(result['current_message_id'], 'u')


if __name__ == '__main__':
    unittest.main()
