"""Compaction checkpoints and usage, without a live database or model provider."""

import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock


class HTTPError(Exception):
    def __init__(self, status_code, detail):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


class CompactionVisibilityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[1] / 'open_webui/utils/context_compaction.py'
        names = {
            '_get_context_summary_from_message',
            '_apply_latest_summary_checkpoint',
            '_estimate_request_tokens',
            '_compaction_history',
            '_resolve_prompt_template',
            'get_chat_compaction_details',
        }
        nodes = [
            node
            for node in ast.parse(source.read_text(encoding='utf-8')).body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names
        ]
        self.ns = {
            'Any': object,
            'DEFAULT_CONTEXT_COMPACTION_PROMPT': 'BUILTIN',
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

    def test_retained_replies_before_checkpoint_was_saved_do_not_trigger_compaction(self):
        checkpoint = {
            'role': 'user',
            'content': 'recent',
            'contextSummary': 'sum',
            'meta': {'contextCompactions': [{'summary': 'sum', 'compaction': {'completed_at': 200}}]},
        }
        old_reply = {
            'role': 'assistant',
            'content': 'reply',
            'usage': {'tokens': 358000},
            'meta': {'request_context': {'prepared_at': 100}},
        }
        estimate = self.ns['_estimate_request_tokens']
        self.assertEqual(estimate([checkpoint, old_reply], '', 'sum'), len('sumrecentreply'))
        new_reply = {**old_reply, 'usage': {'tokens': 1200}, 'meta': {'request_context': {'prepared_at': 201}}}
        self.assertEqual(estimate([checkpoint, old_reply, new_reply], '', 'sum'), 1200)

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
                'compaction_error': lambda error: HTTPError(502, {'code': 'context_compaction_failed'}),
                'request': SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(MODELS={}))),
                'user': None,
                'form_data': {'model': 'test'},
            }
            exec(
                compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), str(source), 'exec'),
                namespace,
            )
            if failure:
                with self.assertRaises(HTTPError):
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
            'Config': SimpleNamespace(get=AsyncMock(return_value={})),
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
        self.assertEqual(result['compaction_count'], 1)
        self.assertEqual(result['context_turns'], 1)
        self.assertEqual(result['context_messages'], 1)
        self.assertEqual(result['context_first_message_id'], 'u')
        self.assertEqual(result['retention_percentage'], 40)

    async def test_usage_threshold_matches_chat_model_global_precedence_and_cap(self):
        source = Path(__file__).resolve().parents[1] / 'open_webui/utils/context_compaction.py'
        names = {'get_chat_context_usage', '_resolve_token_threshold', '_parse_positive_int'}
        nodes = [
            node
            for node in ast.parse(source.read_text(encoding='utf-8')).body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names
        ]
        ns = {
            **self.ns,
            '_load_config': AsyncMock(return_value={'enable': True, 'token_threshold': 300000, 'token_cap': 400000}),
            'Config': SimpleNamespace(get=AsyncMock(return_value={})),
            'Models': SimpleNamespace(
                get_model_by_id=AsyncMock(
                    return_value=SimpleNamespace(
                        params=SimpleNamespace(model_dump=lambda: {'compact_token_threshold': 200000})
                    )
                )
            ),
            'Chats': SimpleNamespace(get_messages_map_by_chat_id=AsyncMock(return_value={})),
            'get_message_list': lambda *args: [],
            '_build_context_usage': lambda tokens, threshold: {'threshold': threshold},
        }
        exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), str(source), 'exec'), ns)
        for chat_threshold, expected in [(300000, 300000), (None, 200000), (500000, 400000)]:
            chat = SimpleNamespace(
                id='synthetic',
                current_message_id=None,
                chat={'models': ['plus'], 'params': {'compact_token_threshold': chat_threshold}},
            )
            result = await ns['get_chat_context_usage'](chat)
            self.assertEqual(result['threshold'], expected)
            self.assertEqual(result['token_cap'], 400000)
        ns['Models'].get_model_by_id.return_value = None
        result = await ns['get_chat_context_usage'](SimpleNamespace(id='synthetic', chat={}, current_message_id=None))
        self.assertEqual(result['threshold'], 300000)

    def test_counts_all_saved_checkpoints_and_tool_loops_without_counting_display_duplicates(self):
        messages = [
            *[{'id': f'u{i}', 'contextSummary': f'summary {i}'} for i in range(7)],
            {
                'id': 'a',
                'output': [
                    {
                        'id': 'cc1',
                        'type': 'open_webui:context_compaction',
                        'call_id': 'c1',
                        'summary': 'tool summary 1',
                    },
                    {
                        'id': 'cc2',
                        'type': 'open_webui:context_compaction',
                        'call_id': 'c2',
                        'summary': 'tool summary 2',
                    },
                    {
                        'id': 'cc3',
                        'type': 'open_webui:context_compaction',
                        'status': 'completed',
                        'summary': 'summary 6',
                    },
                    {'type': 'open_webui:context_compaction', 'status': 'failed'},
                ],
            },
        ]
        events = self.ns['_compaction_history'](messages)
        self.assertEqual(len(events), 9)
        self.assertEqual(sum(event['kind'] == 'tool_loop' for event in events), 2)
        self.assertEqual(len(self.ns['_compaction_history'](messages[:2])), 2)

    def test_snapshot_history_preserves_repeated_runs_and_deduplicates_output_by_id(self):
        snapshot = {
            'id': 'run1',
            'prompt_template': 'saved prompt',
            'prompt_source': 'chat',
            'model': 'summary-model',
            'completed_at': 1234567890,
        }
        messages = [
            {
                'id': 'u',
                'contextSummary': 'latest',
                'meta': {'contextCompactions': [{'summary': 'legacy'}, {'summary': 'latest', 'compaction': snapshot}]},
            },
            {
                'id': 'a',
                'output': [{'type': 'open_webui:context_compaction', 'summary': 'latest', 'compaction': snapshot}],
            },
        ]
        records = self.ns['_compaction_history'](messages)
        self.assertEqual(len(records), 2)
        self.assertIsNone(records[0]['compaction'])
        self.assertEqual(records[1]['compaction']['model'], 'summary-model')
        self.assertEqual(records[1]['timestamp'], 1234567890)
        self.assertFalse(records[1]['timestamp_is_boundary'])

    async def test_default_compaction_prompt_preserves_value_discussion_and_resume_state(self):
        source = Path(__file__).resolve().parents[1] / 'open_webui/utils/context_compaction.py'
        module = ast.parse(source.read_text(encoding='utf-8'))
        assignment = next(
            node
            for node in module.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == 'DEFAULT_CONTEXT_COMPACTION_PROMPT'
                for target in node.targets
            )
        )
        prompt = ast.literal_eval(assignment.value)
        self.assertIn('价值观与重要讨论轨迹', prompt)
        self.assertIn('Previous Summary', prompt)
        self.assertIn('{{RECENT_MESSAGES}}', prompt)

    async def test_details_follow_the_selected_branch_and_show_current_prompt_without_rendering_chat(self):
        configs = [
            ({'compact_prompt_template': 'CUSTOM'}, 'GLOBAL', 'chat', 'CUSTOM'),
            ({}, 'GLOBAL', 'global', 'GLOBAL'),
            ({'compact_prompt_template': ''}, '', 'default', 'BUILTIN'),
        ]
        for params, global_prompt, source, expected in configs:
            ns = {
                **self.ns,
                '_load_config': AsyncMock(return_value={'prompt_template': global_prompt}),
                'Chats': SimpleNamespace(get_messages_map_by_chat_id=AsyncMock(return_value={'a': {}, 'b': {}})),
                'get_message_list': lambda mapping, current: [{'id': current, 'contextSummary': 'synthetic summary'}],
            }
            # Functions execute in their original namespace, so update the test namespace too.
            self.ns.update(ns)
            result = await self.ns['get_chat_compaction_details'](
                SimpleNamespace(id='chat', current_message_id='a', chat={'params': params}), 'b'
            )
            self.assertEqual(result['current_message_id'], 'b')
            self.assertEqual(result['count'], 1)
            self.assertEqual(result['prompt']['source'], source)
            self.assertTrue(result['prompt']['template'].startswith(expected))
            self.assertFalse(result['prompt']['historical_snapshots_available'])
            self.assertNotIn('content', result)
            with self.assertRaises(ValueError):
                await self.ns['get_chat_compaction_details'](SimpleNamespace(id='chat', chat={}), 'other-chat-id')

    async def test_failed_compaction_is_not_retried_within_the_same_request(self):
        from dataclasses import dataclass

        source = Path(__file__).resolve().parents[1] / 'open_webui/utils/context_compaction.py'
        names = {'split_messages', 'MessageSplit'}
        nodes = [
            node
            for node in ast.parse(source.read_text(encoding='utf-8')).body
            if isinstance(node, (ast.AsyncFunctionDef, ast.ClassDef)) and node.name in names
        ]
        config = {'enable': True, 'token_threshold': 50000, 'token_cap': 400000, 'retention_percentage': 40}
        ns = {
            **self.ns,
            'dataclass': dataclass,
            'HTTPException': HTTPError,
            '_load_config': AsyncMock(return_value=config),
            '_resolve_token_threshold': lambda *args: 50000,
            '_estimate_request_tokens': lambda *args: 60000,
            '_find_compaction_boundary': lambda *args: 1,
        }
        exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), str(source), 'exec'), ns)
        messages = [{'role': 'user', 'content': 'old'}, {'role': 'user', 'content': 'new'}]
        detail = {'code': 'context_compaction_failed'}
        with self.assertRaises(HTTPError) as blocked:
            await ns['split_messages'](messages, {'context_compaction_failed': detail})
        self.assertEqual(blocked.exception.detail, detail)
        fresh = await ns['split_messages'](messages, {})
        self.assertEqual(len(fresh.compacted), 1)

    async def test_all_automatic_failure_handlers_stop_before_model_continuation(self):
        import logging

        source = Path(__file__).resolve().parents[1] / 'open_webui/utils/middleware.py'
        tree = ast.parse(source.read_text(encoding='utf-8'))
        handlers = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.ExceptHandler)
            and any(
                isinstance(child, ast.Constant)
                and isinstance(child.value, str)
                and 'compaction failed; stopping generation' in child.value
                for child in ast.walk(node)
            )
        ]
        self.assertEqual(len(handlers), 3)
        for handler in handlers:
            emit = AsyncMock()
            tools = [{'type': 'function_call_output', 'output': 'completed result'}]
            namespace = {
                'provider_failure': HTTPError(402, 'Insufficient Balance'),
                'compaction_error': lambda error: HTTPError(502, {'code': 'context_compaction_failed'}),
                'metadata': {},
                'item': {'status': 'in_progress'},
                'tools': tools,
                'emit_output': emit,
                'log': logging.getLogger('compaction-test'),
            }
            # Run the production handler, then a synthetic next model call.
            body = ast.parse(
                'async def run():\n try:\n  raise provider_failure\n except Exception:\n  pass\n await next_model()'
            ).body[0]
            body.body[0].handlers = [handler]
            namespace['next_model'] = AsyncMock()
            with self.assertLogs('compaction-test', level='ERROR'):
                exec(
                    compile(ast.fix_missing_locations(ast.Module(body=[body], type_ignores=[])), str(source), 'exec'),
                    namespace,
                )
                with self.assertRaises(HTTPError):
                    await namespace['run']()
            namespace['next_model'].assert_not_awaited()
            self.assertEqual(tools, [{'type': 'function_call_output', 'output': 'completed result'}])
            if 'Tool loop' in ast.unparse(handler):
                self.assertEqual(namespace['item']['status'], 'failed')
                emit.assert_awaited_once()

    async def test_failed_compaction_skips_background_models_and_backend_queue(self):
        source = Path(__file__).resolve().parents[1] / 'open_webui/utils/middleware.py'
        function = next(
            node
            for node in ast.parse(source.read_text(encoding='utf-8')).body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == 'background_tasks_handler'
        )
        auth = AsyncMock()
        ns = {'get_verified_user_by_id': auth}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), str(source), 'exec'), ns)
        await ns['background_tasks_handler'](
            {
                'request': None,
                'form_data': {},
                'user': SimpleNamespace(id='u'),
                'metadata': {'context_compaction_failed': {'code': 'context_compaction_failed'}},
                'tasks': {},
                'event_emitter': None,
            }
        )
        auth.assert_not_awaited()

    async def test_details_route_checks_access_before_reading_history(self):
        source = Path(__file__).resolve().parents[1] / 'open_webui/routers/chats.py'
        function = next(
            node
            for node in ast.parse(source.read_text(encoding='utf-8')).body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == 'get_compactions_by_chat_id'
        )
        function.decorator_list = []

        class HTTPError(Exception):
            def __init__(self, status_code, detail):
                self.status_code = status_code

        access = AsyncMock(return_value=None)
        write_access = AsyncMock(return_value=False)
        details = AsyncMock(return_value={'count': 9})
        ns = {
            'Depends': lambda value: None,
            'get_verified_user': None,
            'get_async_session': None,
            'AsyncSession': object,
            'Chats': SimpleNamespace(get_accessible_chat_by_id=access, has_chat_access=write_access),
            'get_chat_compaction_details': details,
            'HTTPException': HTTPError,
        }
        exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), str(source), 'exec'), ns)
        with self.assertRaises(HTTPError) as rejected:
            await ns['get_compactions_by_chat_id']('chat', 'message', user=SimpleNamespace(id='other'))
        self.assertEqual(rejected.exception.status_code, 404)
        details.assert_not_awaited()
        write_access.assert_not_awaited()
        access.return_value = SimpleNamespace(id='chat')
        viewer = SimpleNamespace(id='viewer')
        result = await ns['get_compactions_by_chat_id']('chat', 'message', user=viewer)
        self.assertEqual(result['count'], 9)
        self.assertFalse(result['can_edit'])
        write_access.assert_awaited_once_with('chat', viewer, db=None, permission='write', chat=access.return_value)
        details.assert_awaited_once_with(access.return_value, 'message')
        write_access.return_value = True
        result = await ns['get_compactions_by_chat_id']('chat', 'message', user=viewer)
        self.assertTrue(result['can_edit'])


if __name__ == '__main__':
    unittest.main()
