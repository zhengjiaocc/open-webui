"""Exercise per-chat compaction with isolated persistence and model calls."""

import ast
import asyncio
import collections.abc
import copy
import json
import logging
import time
import unittest
import uuid
from pathlib import Path
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1] / 'open_webui'


class HTTPError(Exception):
    def __init__(self, status_code, detail):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


def load_functions(path, names, namespace):
    source = ast.parse((ROOT / path).read_text(encoding='utf-8'))
    nodes = [
        node for node in source.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names
    ]
    assert {node.name for node in nodes} == set(names)
    module = ast.Module(
        body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), *nodes],
        type_ignores=[],
    )
    exec(compile(ast.fix_missing_locations(module), str(path), 'exec'), namespace)


class ChatCompactionPromptTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.summary = AsyncMock(return_value='new summary')
        self.chats = SimpleNamespace(
            upsert_message_to_chat_by_id_and_message_id=AsyncMock(),
            get_messages_map_by_chat_id=AsyncMock(return_value={}),
        )
        self.ns = {
            'HTTPException': HTTPError,
            '_generate_summary': self.summary,
            '_load_config': AsyncMock(
                return_value={'enable': True, 'prompt_template': 'GLOBAL', 'retention_percentage': 40}
            ),
            'Chats': self.chats,
            'is_saved_chat_id': lambda value: bool(value),
            'is_empty_reply': lambda message: False,
            'get_message_list': lambda messages, current_id: list(messages.values()),
            'log': logging.getLogger(__name__),
            'time': time,
            'uuid': uuid,
            'DEFAULT_CONTEXT_COMPACTION_PROMPT': 'BUILTIN',
        }
        load_functions(
            'utils/context_compaction.py',
            [
                'compaction_error',
                '_resolve_prompt_template',
                '_compaction_snapshot',
                '_save_compaction_checkpoint',
                'compact_messages',
                'compact_chat_branch',
                '_apply_latest_summary_checkpoint',
                '_get_context_summary_from_message',
                '_find_compaction_boundary',
                '_clamp_retention_percentage',
            ],
            self.ns,
        )

    def test_blank_or_invalid_override_uses_global(self):
        for value in [None, '', ' \n ', 42, {}, []]:
            self.assertEqual(
                self.ns['_resolve_prompt_template']('GLOBAL', {'compact_prompt_template': value}), 'GLOBAL'
            )

    def test_plain_instructions_include_history_and_previous_summary(self):
        template = self.ns['_resolve_prompt_template']('GLOBAL', {'compact_prompt_template': '保留人物关系'})
        self.assertTrue(template.startswith('保留人物关系'))
        for variable in ['PREVIOUS_SUMMARY', 'COMPACTED_MESSAGES', 'RECENT_MESSAGES']:
            self.assertEqual(template.count('{{' + variable + '}}'), 1)

    def test_request_uses_saved_prompt_and_explicit_clear_overrides_it(self):
        source = ast.parse((ROOT / 'main.py').read_text(encoding='utf-8'))
        function = next(
            node for node in source.body if isinstance(node, ast.AsyncFunctionDef) and node.name == 'chat_completion'
        )
        assignment = next(
            node
            for node in ast.walk(function)
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == 'compact_prompt_template' for target in node.targets)
        )
        code = compile(ast.Module(body=[assignment], type_ignores=[]), 'main.py', 'exec')
        for params, expected in [
            ({}, 'saved prompt'),
            ({'compact_prompt_template': ''}, ''),
            ({'compact_prompt_template': 'new prompt'}, 'new prompt'),
        ]:
            namespace = {
                'request_params': params,
                'existing_chat': SimpleNamespace(chat={'params': {'compact_prompt_template': 'saved prompt'}}),
            }
            exec(code, namespace)
            self.assertEqual(namespace['compact_prompt_template'], expected)

    def test_full_template_is_not_duplicated(self):
        for template in [
            'Use {{PREVIOUS_SUMMARY}} {{COMPACTED_MESSAGES}} {{RECENT_MESSAGES}}',
            'Use {{PREVIOUS_SUMMARY}} {{MESSAGES}}',
        ]:
            self.assertEqual(
                self.ns['_resolve_prompt_template']('GLOBAL', {'compact_prompt_template': template}), template
            )

    def test_generation_threshold_prefers_request_then_saved_chat_then_model(self):
        source = ast.parse((ROOT / 'main.py').read_text(encoding='utf-8'))
        function = next(
            node for node in source.body if isinstance(node, ast.AsyncFunctionDef) and node.name == 'chat_completion'
        )
        block = next(node for node in function.body if isinstance(node, ast.Try))
        assignments = [
            node
            for node in block.body
            if (
                isinstance(node, ast.Assign)
                and any(
                    isinstance(target, ast.Name) and target.id == 'compact_token_threshold' for target in node.targets
                )
            )
            or (
                isinstance(node, ast.If)
                and any(
                    isinstance(child, ast.Assign)
                    and any(
                        isinstance(target, ast.Name) and target.id == 'compact_token_threshold'
                        for target in child.targets
                    )
                    for child in ast.walk(node)
                )
            )
        ]
        code = compile(ast.fix_missing_locations(ast.Module(body=assignments, type_ignores=[])), 'main.py', 'exec')
        for request, saved, expected in [
            ({'compact_token_threshold': 300000}, 250000, 300000),
            ({}, 300000, 300000),
            ({}, None, 200000),
        ]:
            ns = {
                'form_data': {'params': {'compact_token_threshold': 200000, **request}},
                'request_params': request,
                'model_info_params': {'compact_token_threshold': 200000},
                'existing_chat': SimpleNamespace(chat={'params': {'compact_token_threshold': saved}}),
            }
            exec(code, ns)
            self.assertEqual(ns['compact_token_threshold'], expected)

    def test_request_preserves_saved_compaction_settings_and_explicit_resets(self):
        source = ast.parse((ROOT / 'main.py').read_text(encoding='utf-8'))
        function = next(
            node for node in source.body if isinstance(node, ast.AsyncFunctionDef) and node.name == 'chat_completion'
        )
        assignments = [
            node
            for node in ast.walk(function)
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id in ('saved_compaction_params', 'chat_compaction_params')
                for target in node.targets
            )
        ]
        code = compile(ast.fix_missing_locations(ast.Module(body=assignments, type_ignores=[])), 'main.py', 'exec')
        saved = {
            'compact_model': 'summary-model',
            'compact_model_params': {'temperature': 0},
        }
        cleared = {'compact_model': '', 'compact_model_params': {}}
        for request, chat, expected in [
            ({}, SimpleNamespace(chat={'params': saved}), saved),
            (cleared, SimpleNamespace(chat={'params': saved}), cleared),
            ({}, None, dict.fromkeys(saved)),
        ]:
            ns = {'request_params': request, 'existing_chat': chat}
            exec(code, ns)
            self.assertEqual(ns['chat_compaction_params'], expected)

    async def test_automatic_and_tool_loop_use_current_chat_without_leaking_to_next(self):
        split = SimpleNamespace(
            compacted=[{'role': 'user', 'content': 'old'}],
            messages=[{'role': 'assistant', 'content': 'recent'}],
            system_messages=[],
            summary='previous',
        )
        for metadata, expected in [
            (
                {
                    'params': {
                        'compact_prompt_template': 'keep exact code',
                        'compact_model': 'summary-one',
                        'compact_thinking': 'disabled',
                        'compact_model_params': {'max_tokens': 8192},
                    }
                },
                'keep exact code',
            ),
            (
                {'context_summary': 'tool loop', 'params': {'compact_prompt_template': 'keep tool results'}},
                'keep tool results',
            ),
            ({'params': {}}, 'GLOBAL'),
        ]:
            result = await self.ns['compact_messages'](None, None, None, split, metadata, 'model', {})
            self.assertEqual(result[1], 'new summary')
            self.assertTrue(self.summary.await_args.args[8].startswith(expected))
            self.assertEqual(self.summary.await_args.kwargs['compaction_params'], metadata['params'])

    async def test_manual_compaction_reads_saved_chat_override(self):
        messages = {
            'u1': {'id': 'u1', 'role': 'user', 'content': 'old user'},
            'a1': {'id': 'a1', 'role': 'assistant', 'content': 'old reply'},
            'u2': {'id': 'u2', 'role': 'user', 'content': 'recent user'},
            'a2': {'id': 'a2', 'role': 'assistant', 'content': 'recent reply'},
        }
        chat = SimpleNamespace(
            id='chat-1',
            current_message_id='a2',
            chat={
                'params': {
                    'compact_prompt_template': 'keep timeline',
                    'compact_model': 'summary-two',
                    'compact_thinking': 'disabled',
                    'compact_model_params': {'temperature': 0},
                },
                'history': {'messages': messages},
            },
        )
        result = await self.ns['compact_chat_branch'](None, None, chat, 'model', {})
        self.assertTrue(result['compacted'])
        self.assertEqual(result['dropped_messages'], 2)
        self.assertEqual(result['kept_messages'], 2)
        self.assertTrue(self.summary.await_args.args[8].startswith('keep timeline'))
        self.assertEqual(self.summary.await_args.kwargs['compaction_params'], chat.chat['params'])
        saved = self.chats.upsert_message_to_chat_by_id_and_message_id.await_args
        self.assertEqual(saved.args[:2], ('chat-1', 'u2'))
        self.assertEqual(saved.args[2]['contextSummary'], 'new summary')
        record = saved.args[2]['meta']['contextCompactions'][0]
        self.assertTrue(record['compaction']['prompt_template'].startswith('keep timeline'))
        self.assertEqual(record['compaction']['prompt_source'], 'chat')
        self.assertEqual(record['compaction']['model'], 'model')
        self.assertIn('completed_at', record['compaction'])
        messages['u2'].update(saved.args[2])

        messages.update(
            {
                'u3': {'id': 'u3', 'role': 'user', 'content': 'next user'},
                'a3': {'id': 'a3', 'role': 'assistant', 'content': 'next reply'},
            }
        )
        chat.current_message_id = 'a3'
        chat.chat['params']['compact_prompt_template'] = ''
        second_result = await self.ns['compact_chat_branch'](None, None, chat, 'model', {})
        self.assertTrue(second_result['compacted'])
        self.assertEqual(second_result['dropped_messages'], 2)
        self.assertEqual(second_result['kept_messages'], 2)
        self.assertEqual(self.summary.await_args.args[8], 'GLOBAL')

    async def test_repeated_checkpoint_preserves_old_summary_and_prompt_snapshots(self):
        messages = {'u': {'id': 'u', 'contextSummary': 'legacy summary', 'meta': {'other': 'keep'}}}
        self.chats.get_messages_map_by_chat_id.side_effect = lambda chat_id: messages

        async def save(chat_id, message_id, data, **kwargs):
            messages[message_id].update(data)

        self.chats.upsert_message_to_chat_by_id_and_message_id.side_effect = save
        first = self.ns['_compaction_snapshot']('', {'compact_prompt_template': 'FIRST'}, 'model-a')
        second = self.ns['_compaction_snapshot']('SECOND', {}, 'model-b')
        await self.ns['_save_compaction_checkpoint']('chat', 'u', 'summary one', first, 'previous-reply')
        self.assertEqual(messages['u']['contextSummaryReplyId'], 'previous-reply')
        await self.ns['_save_compaction_checkpoint']('chat', 'u', 'summary two', second)
        self.assertIsNone(messages['u']['contextSummaryReplyId'])
        records = messages['u']['meta']['contextCompactions']
        self.assertEqual(len(records), 3)
        self.assertNotIn('compaction', records[0])
        self.assertTrue(records[1]['compaction']['prompt_template'].startswith('FIRST'))
        self.assertEqual(records[2]['compaction']['prompt_template'], 'SECOND')
        self.assertEqual(messages['u']['meta']['other'], 'keep')
        self.assertEqual(messages['u']['contextSummary'], 'summary two')
        self.assertNotEqual(first['id'], second['id'])

    def test_snapshot_distinguishes_default_global_and_chat_templates(self):
        for global_template, params, source in [
            ('', {}, 'default'),
            ('GLOBAL', {}, 'global'),
            ('GLOBAL', {'compact_prompt_template': 'CHAT'}, 'chat'),
        ]:
            snapshot = self.ns['_compaction_snapshot'](global_template, params, 'model')
            self.assertEqual(snapshot['prompt_source'], source)
            self.assertTrue(snapshot['prompt_template'])
            self.assertNotIn('content', snapshot)

    async def test_generator_records_actual_summary_model_and_rejects_empty_summary(self):
        source = ast.parse((ROOT / 'utils/context_compaction.py').read_text(encoding='utf-8'))
        function = next(
            node for node in source.body if isinstance(node, ast.AsyncFunctionDef) and node.name == '_generate_summary'
        )
        # Replace only the provider imports; exercise the real model selection/render/fallback flow.
        function.body = [node for node in function.body if not isinstance(node, (ast.Import, ast.ImportFrom))]

        class ProviderJSONResponse:
            def __init__(self, payload, status_code=200):
                self.body = json.dumps(payload).encode('utf-8')
                self.status_code = status_code

        for response, expected_method in [
            ({'choices': [{'message': {'content': 'model summary'}}]}, 'summary_prompt'),
            ({'choices': [{'message': {'content': '', 'reasoning_content': 'private thinking'}}]}, ValueError),
            ({'choices': [{'message': {'content': "Sorry, I can't respond to this question."}}]}, ValueError),
            ({'choices': [{'message': {'content': 'partial summary'}, 'finish_reason': 'length'}]}, ValueError),
            ({'choices': [{'message': {'refusal': 'refused'}}]}, ValueError),
            ({'choices': [{'message': {'content': ''}}]}, ValueError),
            ({'error': {'code': 'insufficient_balance', 'message': 'Insufficient Balance'}}, HTTPError),
            (ProviderJSONResponse({'detail': 'Insufficient Balance'}, 402), HTTPError),
        ]:
            ns = {
                'Any': object,
                'copy': copy,
                'add_tether_model': AsyncMock(side_effect=lambda request, user, model, models: models),
                'Config': SimpleNamespace(
                    get_many=AsyncMock(return_value={'chat.context_compaction.model': 'dedicated'})
                ),
                'DEFAULT_CONTEXT_COMPACTION_PROMPT': 'DEFAULT',
                '_message_prefix': lambda message: message['content'],
                'convert_output_to_messages': lambda output: [],
                'get_content_from_message': lambda message: message.get('content'),
                'get_last_user_message': lambda messages: 'synthetic',
                'replace_prompt_variable': lambda template, value: template,
                'replace_messages_variable': lambda template, messages, *args: template,
                'prompt_variables_template': lambda template, variables: template,
                'prompt_template': AsyncMock(side_effect=lambda template, user: template),
                'apply_params_to_form_data': lambda payload, model, params: payload,
                'generate_chat_completion': AsyncMock(return_value=response),
                'JSONCodec': json,
                'JSONResponse': ProviderJSONResponse,
                'HTTPException': HTTPError,
            }
            load_functions('utils/context_compaction.py', ['_response_text', '_validate_summary_text'], ns)
            exec(
                compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), 'generator', 'exec'),
                ns,
            )
            snapshot = {}
            original_metadata = {
                'session_id': 'visible-session',
                'chat_id': 'visible-chat',
                'message_id': 'visible-reply',
            }

            class ScopedRequest:
                def __init__(self, scope):
                    self.scope = scope

                @property
                def state(self):
                    if '_state' not in self.__dict__:
                        self._state = SimpleNamespace(**self.scope['state'])
                    return self._state

            request = ScopedRequest({'type': 'http', 'state': {'metadata': original_metadata}})
            self.assertIs(request.state.metadata, original_metadata)
            invocation = ns['_generate_summary'](
                request,
                None,
                None,
                'original',
                {'original': {}, 'dedicated': {}},
                [{'role': 'user', 'content': 'old'}],
                [{'role': 'user', 'content': 'new'}],
                None,
                'TEMPLATE',
                snapshot=snapshot,
            )
            if isinstance(expected_method, type):
                with self.assertRaises(expected_method):
                    await invocation
                self.assertNotIn('method', snapshot)
            else:
                await invocation
            self.assertEqual(snapshot['model'], 'dedicated')
            if isinstance(expected_method, str):
                self.assertEqual(snapshot['method'], expected_method)
            # A dedicated summarizer failure must not switch to the chat model
            # or issue another paid request with the user's history.
            ns['generate_chat_completion'].assert_awaited_once()
            provider_args = ns['generate_chat_completion'].await_args
            self.assertEqual(provider_args.args[0].state.metadata, {'task': 'context_compaction'})
            self.assertEqual(provider_args.kwargs['form_data']['metadata'], {'task': 'context_compaction'})
            self.assertIs(request.state.metadata, original_metadata)

    def test_response_parser_preserves_quoted_refusals_and_ignores_reasoning(self):
        ns = {'JSONCodec': json, 'JSONResponse': type('Response', (), {}), 'HTTPException': HTTPError}
        load_functions('utils/context_compaction.py', ['_response_text', '_validate_summary_text'], ns)
        summary = 'User reported: "Sorry, I can\'t respond to this question."\nPending: retry.'
        self.assertEqual(ns['_response_text']({'choices': [{'message': {'content': summary}}]}), summary)
        self.assertEqual(
            ns['_response_text']({'output': [{'type': 'reasoning', 'content': [{'text': 'private'}]}]}), ''
        )
        self.assertEqual(
            ns['_response_text'](
                {'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': summary}]}]}
            ),
            summary,
        )
        with self.assertRaises(ValueError):
            ns['_response_text']({'output': [{'type': 'message', 'content': [{'type': 'refusal', 'refusal': 'no'}]}]})

    async def test_compaction_model_parameters_thinking_and_cached_history(self):
        source = ast.parse((ROOT / 'utils/context_compaction.py').read_text(encoding='utf-8'))
        function = next(
            node for node in source.body if isinstance(node, ast.AsyncFunctionDef) and node.name == '_generate_summary'
        )
        function.body = [node for node in function.body if not isinstance(node, (ast.Import, ast.ImportFrom))]
        for provider, cached, thinking in [
            ('openai', False, 'disabled'),
            ('openai', True, 'enabled'),
            ('ollama', False, 'disabled'),
            ('openai', False, ''),
        ]:
            shared = {'temperature': 0.8, 'max_tokens': 100, 'custom_params': {'seed': '42'}}
            ns = {
                'copy': copy,
                'collections': collections,
                'add_tether_model': AsyncMock(side_effect=lambda request, user, model, models: models),
                'Config': SimpleNamespace(
                    get_many=AsyncMock(
                        return_value={'chat.context_compaction.model': 'global', 'system_model.params': shared}
                    )
                ),
                'DEFAULT_CONTEXT_COMPACTION_PROMPT': 'DEFAULT',
                '_message_prefix': lambda message: message['content'],
                'convert_output_to_messages': lambda output: [],
                'get_content_from_message': lambda message: message.get('content'),
                'get_last_user_message': lambda messages: 'synthetic',
                'replace_prompt_variable': lambda template, value: template,
                'replace_messages_variable': lambda template, messages, *args: template,
                'prompt_variables_template': lambda template, variables: template,
                'prompt_template': AsyncMock(side_effect=lambda template, user: template),
                'generate_chat_completion': AsyncMock(return_value='synthetic summary'),
                '_response_text': lambda response: response,
                'JSONCodec': json,
            }
            load_functions('utils/misc.py', ['deep_update'], ns)
            load_functions('utils/payload.py', ['apply_params_to_form_data'], ns)
            exec(
                compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), 'generator', 'exec'),
                ns,
            )
            chat_params = {
                'compact_model': 'original' if cached else 'chosen',
                'compact_thinking': thinking,
                'temperature': 1.9,
                'compact_model_params': {
                    'temperature': 0,
                    'max_tokens': 8192,
                    'custom_params': {
                        'top_p': '0.7',
                        'thinking': '{"type":"enabled"}',
                        'reasoning_effort': 'high',
                        'think': 'false',
                    },
                },
            }
            original = copy.deepcopy(chat_params)
            snapshot = {}
            form_data = {
                'messages': [{'role': 'user', 'content': 'old'}, {'role': 'user', 'content': 'new'}],
                'temperature': 1.9,
                'tools': [{'type': 'function', 'function': {'name': 'fixture_tool'}}],
            }
            await ns['_generate_summary'](
                SimpleNamespace(state=SimpleNamespace()),
                form_data if cached else None,
                None,
                'original',
                {key: {'owned_by': provider} for key in ['original', 'global', 'chosen']},
                [{'role': 'user', 'content': 'old'}],
                [{'role': 'user', 'content': 'new'}],
                None,
                'TEMPLATE',
                snapshot=snapshot,
                compaction_params=chat_params,
            )
            payload = ns['generate_chat_completion'].await_args.kwargs['form_data']
            self.assertEqual(payload['model'], chat_params['compact_model'])
            self.assertEqual(snapshot['model'], chat_params['compact_model'])
            self.assertEqual(snapshot['method'], 'cached_history' if cached else 'summary_prompt')
            options = payload['options'] if provider == 'ollama' else payload
            self.assertEqual(options['temperature'], 0)
            self.assertEqual(options['max_tokens'], 8192)
            self.assertEqual(options['top_p'], 0.7)
            self.assertEqual(options['seed'], 42)
            # A saved legacy switch must never rewrite provider-specific parameters.
            self.assertEqual(options['thinking'], {'type': 'enabled'})
            self.assertEqual(options['reasoning_effort'], 'high')
            self.assertFalse(options['think'])
            self.assertNotIn('enable_thinking', options)
            self.assertFalse(payload['stream'])
            if cached:
                self.assertEqual(payload['tool_choice'], 'none')
            self.assertEqual(chat_params, original)
            self.assertEqual(shared['custom_params']['seed'], '42')
            if cached:
                ns['generate_chat_completion'].reset_mock(return_value=True)
                ns['generate_chat_completion'].return_value = ''
                with self.assertRaises(ValueError):
                    await ns['_generate_summary'](
                        SimpleNamespace(state=SimpleNamespace()),
                        form_data,
                        None,
                        'original',
                        {key: {'owned_by': provider} for key in ['original', 'global', 'chosen']},
                        [{'role': 'user', 'content': 'old'}],
                        [{'role': 'user', 'content': 'new'}],
                        None,
                        'TEMPLATE',
                        compaction_params=chat_params,
                    )
                ns['generate_chat_completion'].assert_awaited_once()
            ns['generate_chat_completion'].reset_mock()
            with self.assertRaises(ValueError):
                await ns['_generate_summary'](
                    None,
                    None,
                    None,
                    'original',
                    {'original': {}},
                    [],
                    [],
                    None,
                    'TEMPLATE',
                    compaction_params={'compact_model': 'missing'},
                )
            ns['generate_chat_completion'].assert_not_awaited()

    def test_refusals_and_incomplete_summaries_have_distinct_failure_reasons(self):
        for text, reason in [
            ('Context compaction returned a refusal instead of a summary', 'refused'),
            ('Context compaction returned no usable summary', 'incomplete_summary'),
        ]:
            failure = self.ns['compaction_error'](ValueError(text), 'summary-model')
            self.assertEqual(failure.detail['reason'], reason)

    async def test_failed_summary_does_not_persist_a_checkpoint(self):
        self.summary.side_effect = ValueError('no usable summary')
        metadata = {'chat_id': 'saved-chat', 'message_id': None}
        split = SimpleNamespace(
            compacted=[{'role': 'user', 'content': 'old'}],
            messages=[{'id': 'u', 'role': 'user', 'content': 'new'}],
            system_messages=[],
            summary='existing',
        )
        with self.assertRaises(HTTPError) as failure:
            await self.ns['compact_messages'](None, None, None, split, metadata, 'model', {})
        self.assertEqual(failure.exception.detail['code'], 'context_compaction_failed')
        self.assertEqual(metadata['context_compaction_failed'], failure.exception.detail)
        self.chats.upsert_message_to_chat_by_id_and_message_id.assert_not_awaited()
        self.assertNotIn('last_compaction', metadata)

    def test_failure_categories_do_not_expose_raw_provider_details(self):
        for status, reason in [
            (402, 'insufficient_balance'),
            (401, 'authentication'),
            (429, 'rate_limit'),
            (500, 'provider_error'),
        ]:
            failure = self.ns['compaction_error'](HTTPError(status, 'PRIVATE_PROVIDER_DATA'), 'summary-model')
            self.assertEqual(failure.detail['reason'], reason)
            self.assertEqual(failure.detail['model'], 'summary-model')
            self.assertNotIn('PRIVATE_PROVIDER_DATA', str(failure.detail))
            self.assertIs(self.ns['compaction_error'](failure), failure)

    async def test_manual_failure_keeps_existing_checkpoints(self):
        self.summary.side_effect = HTTPError(402, 'Insufficient Balance')
        self.chats.get_messages_map_by_chat_id.return_value = {
            'u1': {'id': 'u1', 'role': 'user', 'content': 'old user'},
            'a1': {'id': 'a1', 'role': 'assistant', 'content': 'old reply'},
            'u2': {'id': 'u2', 'role': 'user', 'content': 'recent user'},
            'a2': {'id': 'a2', 'role': 'assistant', 'content': 'recent reply'},
        }
        chat = SimpleNamespace(id='chat', current_message_id='a2', chat={})
        with self.assertRaises(HTTPError) as failure:
            await self.ns['compact_chat_branch'](None, None, chat, 'summary-model', {})
        self.assertEqual(failure.exception.detail['reason'], 'insufficient_balance')
        self.chats.upsert_message_to_chat_by_id_and_message_id.assert_not_awaited()

    def test_custom_template_is_removed_from_provider_parameters(self):
        load_functions('utils/payload.py', ['apply_params_to_form_data', 'remove_open_webui_params'], self.ns)
        for provider in ['openai', 'ollama']:
            body = {
                'params': {
                    'compact_prompt_template': 'PRIVATE INSTRUCTIONS',
                    'compact_model': 'other',
                    'compact_model_params': {'temperature': 0},
                    'compact_thinking': 'disabled',
                    'temperature': 0.5,
                }
            }
            result = self.ns['apply_params_to_form_data'](body, {'owned_by': provider})
            self.assertNotIn('compact_prompt_template', result)
            self.assertNotIn('compact_prompt_template', result.get('options', {}))
            for key in ['compact_model', 'compact_model_params', 'compact_thinking']:
                self.assertNotIn(key, result)
                self.assertNotIn(key, result.get('options', {}))
        self.assertEqual(
            self.ns['remove_open_webui_params'](
                {
                    'compact_prompt_template': 'PRIVATE INSTRUCTIONS',
                    'temperature': 0.5,
                }
            ),
            {'temperature': 0.5},
        )


class ManualCompactionRunTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.chat = SimpleNamespace(id='chat', current_message_id='last', meta={})
        self.active = {}
        self.gate = asyncio.Event()
        self.lock = asyncio.Lock()

        @asynccontextmanager
        async def transaction(chat_id):
            async with self.lock:
                yield None, self.chat

        async def create_run(redis, coroutine, id, run_id):
            task = asyncio.create_task(coroutine)
            self.active[run_id] = task
            return run_id, task

        async def compact(*args):
            await self.gate.wait()
            return {'compacted': True}

        self.ns = {
            'asyncio': asyncio,
            'time': time,
            'uuid4': uuid.uuid4,
            'Chats': SimpleNamespace(
                _chat_transaction=transaction,
                get_chat_metadata_by_id=AsyncMock(side_effect=lambda chat_id: self.chat),
            ),
            'create_run': create_run,
            'list_run_ids_by_item_id': AsyncMock(side_effect=lambda *args: list(self.active)),
            'compact_chat_branch': AsyncMock(side_effect=compact),
            'publish_event': AsyncMock(),
            'EVENTS': SimpleNamespace(CHAT_COMPACTED='compacted'),
            'compaction_error': lambda error, model_id: SimpleNamespace(
                detail={'code': 'context_compaction_failed', 'reason': 'provider_error'}
            ),
        }
        load_functions(
            'utils/manual_compaction.py',
            ['save_manual_compaction', 'get_manual_compaction', 'run_manual_compaction', 'start_manual_compaction'],
            self.ns,
        )
        self.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=None, MODELS={})))

    async def test_refresh_and_duplicate_click_keep_one_running_compaction(self):
        start = self.ns['start_manual_compaction']
        first = await start(self.request, None, self.chat, 'model')
        second = await start(self.request, None, self.chat, 'model')
        self.assertEqual(first['id'], second['id'])
        self.assertEqual(len(self.active), 1)
        refreshed = await self.ns['get_manual_compaction'](None, 'chat')
        self.assertEqual(refreshed['status'], 'in_progress')
        self.gate.set()
        await asyncio.gather(*self.active.values())
        refreshed = await self.ns['get_manual_compaction'](None, 'chat')
        self.assertEqual(refreshed['status'], 'completed')
        self.assertTrue(refreshed['result']['compacted'])
        self.ns['compact_chat_branch'].assert_awaited_once()

    async def test_failure_and_process_interruption_remain_visible(self):
        self.ns['compact_chat_branch'].side_effect = ValueError('provider failed')
        await self.ns['start_manual_compaction'](self.request, None, self.chat, 'model')
        await asyncio.gather(*self.active.values())
        self.assertEqual(self.chat.meta['manual_compaction']['status'], 'failed')
        self.chat.meta['manual_compaction'] = {'id': 'lost-run', 'status': 'in_progress'}
        state = await self.ns['get_manual_compaction'](None, 'chat')
        self.assertEqual(state['status'], 'failed')
        self.assertEqual(state['error']['reason'], 'interrupted')

    async def test_cancelled_run_saves_failure_and_old_run_cannot_replace_new_status(self):
        state = await self.ns['start_manual_compaction'](self.request, None, self.chat, 'model')
        await asyncio.sleep(0)
        task = self.active[state['id']]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(self.chat.meta['manual_compaction']['error']['reason'], 'interrupted')
        self.chat.meta['manual_compaction'] = {'id': 'new-run', 'status': 'in_progress'}
        await self.ns['save_manual_compaction']('chat', state['id'], status='completed')
        self.assertEqual(self.chat.meta['manual_compaction']['id'], 'new-run')
        self.assertEqual(self.chat.meta['manual_compaction']['status'], 'in_progress')

    async def test_status_poll_cannot_overwrite_a_run_that_just_completed(self):
        self.chat.meta['manual_compaction'] = {'id': 'run', 'status': 'completed'}
        state = await self.ns['save_manual_compaction']('chat', 'run', expected_status='in_progress', status='failed')
        self.assertEqual(state['status'], 'completed')


if __name__ == '__main__':
    unittest.main()
