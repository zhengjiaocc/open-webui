"""A parentless tool result must not replace an existing conversation branch."""

import ast
import copy
import time
import unittest
from pathlib import Path
from types import SimpleNamespace


class PartialMessageBranchTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'open_webui/models/chats.py'
        module = ast.parse(path.read_text(encoding='utf-8'))
        cls = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == 'ChatTable')
        methods = [
            node
            for node in cls.body
            if isinstance(node, ast.FunctionDef)
            and node.name in {'upsert_message_to_history', '_add_child_id_to_parent'}
        ]
        for method in methods:
            method.decorator_list = []
        ns = {'time': time}
        exec(compile(ast.fix_missing_locations(ast.Module(body=methods, type_ignores=[])), str(path), 'exec'), ns)
        ns['ChatTable'] = SimpleNamespace(_add_child_id_to_parent=ns['_add_child_id_to_parent'])
        self.upsert = ns['upsert_message_to_history']
        self.history = {
            'currentId': 'a',
            'messages': {
                'u': {'id': 'u', 'role': 'user', 'content': 'question', 'parentId': None, 'childrenIds': ['a']},
                'a': {'id': 'a', 'role': 'assistant', 'content': 'answer', 'parentId': 'u', 'childrenIds': []},
            },
        }

    def test_parentless_failed_tool_output_is_saved_without_switching_current_branch(self):
        before = copy.deepcopy(self.history['messages'])
        self.upsert(
            self.history,
            'orphan',
            {
                'done': True,
                'output': [
                    {'type': 'function_call', 'call_id': 'call', 'name': 'missing', 'status': 'failed'},
                    {'type': 'function_call_output', 'call_id': 'call', 'output': []},
                ],
            },
        )
        self.assertEqual(self.history['currentId'], 'a')
        self.assertIn('orphan', self.history['messages'])
        self.assertIsNone(self.history['messages']['orphan']['parentId'])
        for key in before:
            self.assertEqual(before[key], self.history['messages'][key])

    def test_parented_new_turn_and_inferred_parent_still_select_the_new_message(self):
        self.upsert(self.history, 'next', {'role': 'user', 'parentId': 'a', 'content': 'next'})
        self.assertEqual(self.history['currentId'], 'next')
        self.history['messages']['next']['childrenIds'] = ['reply']
        self.upsert(self.history, 'reply', {'role': 'assistant', 'content': 'reply'})
        self.assertEqual(self.history['currentId'], 'reply')
        self.assertEqual(self.history['messages']['reply']['parentId'], 'next')

    def test_first_root_and_updates_to_existing_message_remain_supported(self):
        history = {'messages': {}, 'currentId': None}
        self.upsert(history, 'first', {'role': 'user', 'content': 'first'})
        self.assertEqual(history['currentId'], 'first')
        self.upsert(self.history, 'a', {'done': True})
        self.assertEqual(self.history['currentId'], 'a')


if __name__ == '__main__':
    unittest.main()
