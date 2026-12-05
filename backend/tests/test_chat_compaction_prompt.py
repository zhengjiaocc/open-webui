"""Exercise per-chat compaction with isolated persistence and model calls."""

import ast
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1] / 'open_webui'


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
            '_generate_summary': self.summary,
            '_load_config': AsyncMock(return_value={'enable': True, 'prompt_template': 'GLOBAL'}),
            'Chats': self.chats,
            'is_saved_chat_id': lambda value: bool(value),
            'is_empty_reply': lambda message: False,
            'get_message_list': lambda messages, current_id: list(messages.values()),
            'log': logging.getLogger(__name__),
        }
        load_functions(
            'utils/context_compaction.py',
            [
                '_resolve_prompt_template',
                'compact_messages',
                'compact_chat_branch',
                '_apply_latest_summary_checkpoint',
                '_get_context_summary_from_message',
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

    async def test_automatic_and_tool_loop_use_current_chat_without_leaking_to_next(self):
        split = SimpleNamespace(
            compacted=[{'role': 'user', 'content': 'old'}],
            messages=[{'role': 'assistant', 'content': 'recent'}],
            system_messages=[],
            summary='previous',
        )
        for metadata, expected in [
            ({'params': {'compact_prompt_template': 'keep exact code'}}, 'keep exact code'),
            (
                {'context_summary': 'tool loop', 'params': {'compact_prompt_template': 'keep tool results'}},
                'keep tool results',
            ),
            ({'params': {}}, 'GLOBAL'),
        ]:
            result = await self.ns['compact_messages'](None, None, None, split, metadata, 'model', {})
            self.assertEqual(result[1], 'new summary')
            self.assertTrue(self.summary.await_args.args[8].startswith(expected))

    async def test_manual_compaction_reads_saved_chat_override(self):
        messages = {
            'u': {'id': 'u', 'role': 'user', 'content': 'old'},
            'a': {'id': 'a', 'role': 'assistant', 'content': 'recent'},
        }
        chat = SimpleNamespace(
            id='chat-1',
            current_message_id='a',
            chat={
                'params': {'compact_prompt_template': 'keep timeline'},
                'history': {'messages': messages},
            },
        )
        result = await self.ns['compact_chat_branch'](None, None, chat, 'model', {})
        self.assertTrue(result['compacted'])
        self.assertTrue(self.summary.await_args.args[8].startswith('keep timeline'))
        self.chats.upsert_message_to_chat_by_id_and_message_id.assert_awaited_once_with(
            'chat-1',
            'a',
            {'contextSummary': 'new summary'},
            touch=False,
        )
        chat.chat['params']['compact_prompt_template'] = ''
        await self.ns['compact_chat_branch'](None, None, chat, 'model', {})
        self.assertEqual(self.summary.await_args.args[8], 'GLOBAL')

    def test_custom_template_is_removed_from_provider_parameters(self):
        load_functions('utils/payload.py', ['apply_params_to_form_data', 'remove_open_webui_params'], self.ns)
        for provider in ['openai', 'ollama']:
            body = {'params': {'compact_prompt_template': 'PRIVATE INSTRUCTIONS', 'temperature': 0.5}}
            result = self.ns['apply_params_to_form_data'](body, {'owned_by': provider})
            self.assertNotIn('compact_prompt_template', result)
            self.assertNotIn('compact_prompt_template', result.get('options', {}))
        self.assertEqual(
            self.ns['remove_open_webui_params'](
                {
                    'compact_prompt_template': 'PRIVATE INSTRUCTIONS',
                    'temperature': 0.5,
                }
            ),
            {'temperature': 0.5},
        )


if __name__ == '__main__':
    unittest.main()
