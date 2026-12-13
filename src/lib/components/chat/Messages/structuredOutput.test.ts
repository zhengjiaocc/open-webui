import { describe, expect, it } from 'vitest';
import { buildOutputDisplayItems, stripDsmlToolMarkup } from './structuredOutput';

const call = `<｜DSML｜ calls>
<｜DSML｜ invoke name="generate_image">
<｜DSML｜ parameter name="size" string="true">1024x1024</｜DSML｜ parameter>
</｜DSML｜ invoke>
</｜DSML｜ calls>`;

describe('DSML in assistant replies', () => {
	it('keeps the response text and hides the saved tool envelope', () => {
		const output = [
			{
				type: 'message',
				content: [{ text: `图片已生成。\n${call}\n你可以查看图片。` }]
			}
		];
		expect(buildOutputDisplayItems(output)).toMatchObject([
			{ type: 'message', text: '图片已生成。\n\n你可以查看图片。' }
		]);
	});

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
