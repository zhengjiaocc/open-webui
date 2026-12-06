"""Separate billable multi-call totals from the latest request's occupancy."""

import ast
import unittest
from numbers import Number
from pathlib import Path


class ContextUsageMergeTests(unittest.TestCase):
    def test_context_is_last_call_while_cost_and_tokens_still_accumulate(self):
        source = Path(__file__).resolve().parents[1] / 'open_webui/utils/response.py'
        names = {
            'usage_counter',
            'normalize_usage',
            '_is_numeric_usage_value',
            '_merge_numeric_usage_map',
            'merge_usage',
        }
        tree = ast.parse(source.read_text(encoding='utf-8'))
        nodes = [
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name in names
            or isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id.startswith('USAGE_') for t in node.targets)
        ]
        ns = {'Number': Number}
        exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), str(source), 'exec'), ns)
        first = ns['merge_usage']({}, {'input_tokens': 178000, 'output_tokens': 200, 'cost': 1})
        # Some Responses-compatible services include zeroed Chat Completions aliases.
        merged = ns['merge_usage'](
            first, {'input_tokens': 179000, 'output_tokens': 300, 'prompt_tokens': 0, 'completion_tokens': 0, 'cost': 2}
        )
        self.assertEqual(merged['input_tokens'], 357000)
        self.assertEqual(merged['output_tokens'], 500)
        self.assertEqual(merged['context_tokens'], 179300)
        self.assertEqual(merged['cost'], 3)
        self.assertEqual(first['context_tokens'], 178200)


if __name__ == '__main__':
    unittest.main()
