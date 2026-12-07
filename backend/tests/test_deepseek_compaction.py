"""Exercise production replay/compaction helpers without starting WebUI's database or servers."""

import ast
import copy
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'open_webui' / 'utils'


def load_functions(filename, names, namespace):
    module = ast.parse((ROOT / filename).read_text(encoding='utf-8'))
    nodes = [node for node in ast.walk(module) if isinstance(node, ast.FunctionDef) and node.name in names]
    if {node.name for node in nodes} != set(names):
        raise AssertionError('Production helper missing')
    compiled = ast.Module(
        body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), *nodes],
        type_ignores=[],
    )
    exec(compile(ast.fix_missing_locations(compiled), filename, 'exec'), namespace)


class DeepSeekCompactionTests(unittest.TestCase):
    def setUp(self):
        self.ns = {'JSONCodec': json, 'json': json, 're': re}
        load_functions(
            'tool_calling.py',
            ['prepare_tool_call', 'normalize_arguments', 'parse_arguments', '_check_json_value'],
            self.ns,
        )
        # No schema coercion is needed for the valid, schema-free fixture calls.
        self.ns.update({'ast': ast, 'math': __import__('math'), 'copy': copy})
        load_functions(
            'misc.py',
            [
                'get_reasoning_details',
                'get_provider_function',
                'merge_tool_call_batches',
                'convert_output_to_messages',
                'reconcile_tool_pairs',
                'get_paired_tool_call_ids',
                'get_content_from_message',
                'get_output_text',
            ],
            self.ns,
        )
        load_functions(
            'middleware.py', ['get_reasoning_format', 'process_messages_with_output', 'get_request_messages'], self.ns
        )
        load_functions(
            'context_compaction.py',
            [
                '_apply_latest_summary_checkpoint',
                '_get_context_summary_from_message',
                '_find_compaction_boundary',
                '_clamp_retention_percentage',
            ],
            self.ns,
        )
        self.model = {
            'id': 'my-workspace-model',
            'owned_by': 'openai',
            'info': {'base_model_id': 'gateway.deepseek-v4-flash'},
        }
        self.ns['model'] = self.model

    def output(self, call_id, thought):
        return [
            {'type': 'reasoning', 'content': [{'type': 'output_text', 'text': thought}]},
            {'type': 'function_call', 'call_id': call_id, 'name': 'lookup', 'arguments': '{}', 'status': 'completed'},
            {'type': 'function_call_output', 'call_id': call_id, 'output': [{'type': 'input_text', 'text': 'result'}]},
        ]

    def test_workspace_and_provider_routing(self):
        get_format = self.ns['get_reasoning_format']
        self.assertEqual(get_format(self.model), 'reasoning_content')
        self.assertEqual(get_format({'id': 'DeepSeek-V4-F'}), 'reasoning_content')
        self.assertEqual(get_format({'id': 'alias', 'provider': 'deepseek'}), 'reasoning_content')
        self.assertEqual(get_format({**self.model, 'provider': 'openrouter'}), 'reasoning')
        self.assertEqual(get_format({**self.model, 'provider': 'vllm'}), 'reasoning')
        self.assertEqual(get_format({**self.model, 'owned_by': 'ollama'}), 'thinking')
        self.assertEqual(get_format({'provider': 'llama.cpp'}), 'reasoning_content')
        self.assertIsNone(get_format({'id': 'gpt-4.1', 'owned_by': 'openai'}))

    def test_compaction_checkpoint_replays_exact_retained_reasoning(self):
        output = [
            *self.output('old', 'old thought'),
            *self.output('kept', 'exact retained thought'),
            {'type': 'open_webui:context_compaction', 'call_id': 'kept', 'summary': 'summary of old rounds'},
        ]
        original = [{'role': 'user', 'content': 'question'}, {'id': 'reply', 'role': 'assistant', 'output': output}]
        trimmed, summary = self.ns['_apply_latest_summary_checkpoint'](copy.deepcopy(original))
        self.assertEqual(summary, 'summary of old rounds')
        request = self.ns['get_request_messages'](trimmed)
        assistant = next(message for message in request if message.get('tool_calls'))
        self.assertEqual(assistant['reasoning_content'], 'exact retained thought')
        self.assertEqual(assistant['tool_calls'][0]['id'], 'kept')
        self.assertEqual(next(message for message in request if message['role'] == 'tool')['tool_call_id'], 'kept')
        self.assertNotIn('old thought', json.dumps(request))
        self.assertEqual(original[1]['output'], output)

    def test_conversation_compaction_keeps_at_least_128_original_messages(self):
        split = self.ns['_find_compaction_boundary']
        for count in (64, 128, 129, 160, 321, 600):
            messages = [{'role': 'user' if i % 2 == 0 else 'assistant'} for i in range(count)]
            boundary = split(messages)
            self.assertGreaterEqual(count - boundary, min(count, 128))
            if boundary:
                self.assertEqual(messages[boundary]['role'], 'user')
        self.assertEqual(split([{'role': 'user'}, {'role': 'assistant'}] * 80), 32)

    def test_tool_loop_compaction_retains_reasoning_and_empty_tool_field(self):
        replay = self.ns['convert_output_to_messages'](
            [*self.output('first', 'first thought'), *self.output('second', 'second thought')],
            raw=True,
            reasoning_format=self.ns['get_reasoning_format'](self.model),
        )
        split_at = self.ns['_find_compaction_boundary'](replay)
        self.assertGreater(split_at, 0)
        kept = copy.deepcopy(replay[split_at:])
        kept[0]['contextSummary'] = 'earlier rounds'
        request = self.ns['get_request_messages'](kept)
        self.assertEqual(request[0], {'role': 'system', 'content': '[CONVERSATION SUMMARY]\nearlier rounds'})
        self.assertEqual(request[1]['reasoning_content'], 'second thought')
        self.assertNotIn('contextSummary', json.dumps(request))
        output = self.output('no-thought', '')[1:]
        request = self.ns['get_request_messages']([{'role': 'assistant', 'output': output}])
        self.assertEqual(request[0]['reasoning_content'], '')


if __name__ == '__main__':
    unittest.main()
