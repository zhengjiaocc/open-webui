import { describe, expect, it } from 'vitest';
import { buildOutputDisplayItems, stripDsmlToolMarkup, type OutputItem } from './structuredOutput';

const call = `<｜DSML｜ calls>
<｜DSML｜ invoke name="generate_image">
<｜DSML｜ parameter name="size" string="true">1024x1024</｜DSML｜ parameter>
</｜DSML｜ invoke>
</｜DSML｜ calls>`;

describe('inline reasoning in saved mixed-format replies', () => {
	const nativeReasoning: OutputItem = {
		type: 'reasoning',
		status: 'completed',
		attributes: { type: 'reasoning_content' },
		content: [{ text: 'Native reasoning.' }]
	};

	it('renders tagged reasoning before the tool call and preserves the final answer', () => {
		const output = [
			nativeReasoning,
			{ type: 'message', content: [{ text: '<thinking>Inline reasoning.</thinking>' }] },
			{ type: 'function_call', call_id: 'image-tool', name: 'generate_image' },
			{ type: 'function_call_output', call_id: 'image-tool' },
			{ type: 'message', content: [{ text: 'Final answer.' }] }
		];

		expect(buildOutputDisplayItems(output)).toMatchObject([
			{
				type: 'detail_group',
				tokens: [
					{ text: '> Native reasoning.', attributes: { type: 'reasoning' } },
					{ text: '> Inline reasoning.', attributes: { type: 'reasoning', done: 'true' } },
					{ attributes: { type: 'tool_calls', id: 'image-tool' } }
				]
			},
			{ type: 'message', text: 'Final answer.' }
		]);
	});

	it('keeps code samples and prose around the reasoning block', () => {
		const code = '`<thinking>example</thinking>`\n\n```xml\n<think>example</think>\n```\n\n';
		const output = [
			nativeReasoning,
			{
				type: 'message',
				content: [{ text: `${code}<thinking>Reasoning.</thinking>Final answer.` }]
			}
		];

		expect(buildOutputDisplayItems(output)).toMatchObject([
			{ type: 'detail_single', token: { text: '> Native reasoning.' } },
			{ type: 'message', text: code },
			{ type: 'detail_single', token: { text: '> Reasoning.' } },
			{ type: 'message', text: 'Final answer.' }
		]);
	});

	it('ends unclosed reasoning at the following native tool call', () => {
		const output = [
			{ ...nativeReasoning, content: [{ text: '\n' }] },
			{ type: 'message', content: [{ text: '<thinking>Prepare image prompt.' }] },
			{ type: 'function_call', call_id: 'image-tool', name: 'generate_image' },
			{ type: 'function_call_output', call_id: 'image-tool' },
			{ type: 'message', content: [{ text: 'Image is ready.' }] }
		];

		expect(buildOutputDisplayItems(output)).toMatchObject([
			{
				type: 'detail_group',
				tokens: [
					{ text: '> Prepare image prompt.', attributes: { type: 'reasoning', done: 'true' } },
					{ attributes: { type: 'tool_calls', id: 'image-tool' } }
				]
			},
			{ type: 'message', text: 'Image is ready.' }
		]);
	});
});

describe('DSML in assistant replies', () => {
	it.each([call, call.replaceAll('｜', '｜｜'), call.replaceAll('｜', '||')])(
		'keeps surrounding response text and hides the saved tool envelope (%#)',
		(envelope) => {
			const output = [
				{
					type: 'message',
					content: [{ text: `图片已生成。\n${envelope}\n你可以查看图片。` }]
				}
			];
			expect(buildOutputDisplayItems(output)).toMatchObject([
				{ type: 'message', text: '图片已生成。\n\n你可以查看图片。' }
			]);
		}
	);

	it('hides tool parameters before the closing tag arrives', () => {
		expect(stripDsmlToolMarkup(`图片已生成。\n${call.split('</｜DSML｜ invoke>')[0]}`)).toBe(
			'图片已生成。\n'
		);
	});

	it('preserves protocol examples in code fences', () => {
		const example = `\`\`\`text\n${call}\n\`\`\``;
		expect(stripDsmlToolMarkup(example)).toBe(example);
	});
});
