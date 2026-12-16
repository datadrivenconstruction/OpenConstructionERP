import { describe, expect, it } from 'vitest';
import { docChatHtml } from '../docChatMarkdown';

describe('docChatHtml', () => {
  it('renders bold, code and pipe tables instead of raw markup', () => {
    const html = docChatHtml('| A | B |\n|---|---|\n| `x` | **y** |\n\n**Note:** done');
    expect(html).toContain('<table');
    expect(html).toContain('<strong>y</strong>');
    expect(html).toContain('<code');
    expect(html).not.toContain('**');
  });

  it('strips scripts', () => {
    expect(docChatHtml('<script>alert(1)</script>')).not.toContain('<script');
  });
});

describe('docChatHtml headings and lists', () => {
  it('renders headings and bullets without the markup characters', () => {
    const html = docChatHtml('### Three points\n- first\n## Page 2');
    expect(html).not.toContain('#');
    expect(html).toContain('<strong');
    expect(html).toContain('\u2022 first');
  });
});
