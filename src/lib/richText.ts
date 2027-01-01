export interface RichTextToken {
  text: string;
  bold: boolean;
  italic: boolean;
  underline: boolean;
  highlight: boolean;
}

type FormatKey = 'bold' | 'italic' | 'underline' | 'highlight';

const TAG_TO_FORMAT: Record<string, FormatKey> = {
  b: 'bold',
  strong: 'bold',
  i: 'italic',
  em: 'italic',
  u: 'underline',
  mark: 'highlight',
};

const FORMAT_TAG_RE = /<(\/?)(b|strong|i|em|u|mark)\s*>/gi;

/**
 * Deterministically parses our canonical inline rich-text tags (<b>, <strong>, <i>, <em>, <u>, <mark>)
 * into flat styled runs while preserving literal non-tag characters like '&' and '< 5' unchanged.
 */
export function parseRichTextTokens(input: string | null | undefined): RichTextToken[] {
  const source = typeof input === 'string' ? input : String(input ?? '');
  if (!source) return [];

  const stack: FormatKey[] = [];
  const tokens: RichTextToken[] = [];
  let lastIndex = 0;

  const pushText = (chunk: string) => {
    if (!chunk) return;
    const bold = stack.includes('bold');
    const italic = stack.includes('italic');
    const underline = stack.includes('underline');
    const highlight = stack.includes('highlight');

    const prev = tokens[tokens.length - 1];
    if (
      prev &&
      prev.bold === bold &&
      prev.italic === italic &&
      prev.underline === underline &&
      prev.highlight === highlight
    ) {
      prev.text += chunk;
      return;
    }

    tokens.push({
      text: chunk,
      bold,
      italic,
      underline,
      highlight,
    });
  };

  FORMAT_TAG_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = FORMAT_TAG_RE.exec(source)) !== null) {
    if (match.index > lastIndex) {
      pushText(source.slice(lastIndex, match.index));
    }
    const isClosing = match[1] === '/';
    const tag = match[2].toLowerCase();
    const format = TAG_TO_FORMAT[tag];
    if (format) {
      if (!isClosing) {
        stack.push(format);
      } else {
        const idx = stack.lastIndexOf(format);
        if (idx !== -1) {
          stack.splice(idx, 1);
        }
      }
    }
    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < source.length) {
    pushText(source.slice(lastIndex));
  }

  return tokens;
}

export function stripRichTextTags(input: string | null | undefined): string {
  const tokens = parseRichTextTokens(input);
  return tokens.map((token) => token.text).join('');
}

export function hasRichTextMarkup(input: string | null | undefined): boolean {
  if (!input) return false;
  FORMAT_TAG_RE.lastIndex = 0;
  return FORMAT_TAG_RE.test(input);
}

function escapeHtmlText(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

/**
 * Converts a stored canonical rich-text string into safe HTML containing only
 * <b>, <i>, <u>, <mark>, and <br> tags for initializing the controlled contentEditable surface.
 */
export function richTextToEditorHtml(input: string | null | undefined, multiline = false): string {
  const tokens = parseRichTextTokens(input);
  return tokens
    .map((token) => {
      let chunk = escapeHtmlText(token.text);
      if (multiline) {
        chunk = chunk.replace(/\r\n|\r|\n/g, '<br>');
      }
      if (token.highlight) chunk = `<mark>${chunk}</mark>`;
      if (token.underline) chunk = `<u>${chunk}</u>`;
      if (token.italic) chunk = `<i>${chunk}</i>`;
      if (token.bold) chunk = `<b>${chunk}</b>`;
      return chunk;
    })
    .join('');
}

function wrapWithCanonicalTags(text: string, formats: Record<FormatKey, boolean>): string {
  if (!text) return '';
  let out = text;
  if (formats.highlight) out = `<mark>${out}</mark>`;
  if (formats.underline) out = `<u>${out}</u>`;
  if (formats.italic) out = `<i>${out}</i>`;
  if (formats.bold) out = `<b>${out}</b>`;
  return out;
}

/**
 * Serializes a contentEditable DOM subtree into our canonical string representation
 * by walking childNodes directly so plain '&' and '<' characters stay unescaped.
 */
export function serializeEditorElement(root: HTMLElement, multiline = false): string {
  const runs: Array<{ text: string; formats: Record<FormatKey, boolean> }> = [];

  const pushRun = (text: string, formats: Record<FormatKey, boolean>) => {
    if (!text) return;
    const prev = runs[runs.length - 1];
    if (
      prev &&
      prev.formats.bold === formats.bold &&
      prev.formats.italic === formats.italic &&
      prev.formats.underline === formats.underline &&
      prev.formats.highlight === formats.highlight
    ) {
      prev.text += text;
      return;
    }
    runs.push({ text, formats: { ...formats } });
  };

  const BLOCK_TAGS = new Set(['DIV', 'P', 'LI', 'H1', 'H2', 'H3', 'H4', 'SECTION']);

  const walk = (node: Node, inherited: Record<FormatKey, boolean>, isRoot = false) => {
    if (node.nodeType === Node.TEXT_NODE) {
      let text = (node.nodeValue ?? '').replace(/\u00a0/g, ' ');
      if (!multiline) {
        text = text.replace(/[\r\n]+/g, ' ');
      }
      pushRun(text, inherited);
      return;
    }

    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const el = node as HTMLElement;
    const tag = el.tagName.toUpperCase();

    if (tag === 'BR') {
      if (multiline) {
        pushRun('\n', inherited);
      }
      return;
    }

    const nextFormats: Record<FormatKey, boolean> = {
      bold: inherited.bold || tag === 'B' || tag === 'STRONG' || el.style.fontWeight === 'bold' || Number(el.style.fontWeight) >= 600,
      italic: inherited.italic || tag === 'I' || tag === 'EM' || el.style.fontStyle === 'italic',
      underline: inherited.underline || tag === 'U' || el.style.textDecoration.includes('underline'),
      highlight: inherited.highlight || tag === 'MARK',
    };

    const isBlock = !isRoot && BLOCK_TAGS.has(tag);
    if (isBlock && multiline && runs.length > 0 && !runs[runs.length - 1].text.endsWith('\n')) {
      pushRun('\n', inherited);
    }

    for (let i = 0; i < el.childNodes.length; i += 1) {
      walk(el.childNodes[i], nextFormats, false);
    }
  };

  walk(root, { bold: false, italic: false, underline: false, highlight: false }, true);

  let serialized = runs.map((run) => wrapWithCanonicalTags(run.text, run.formats)).join('');
  if (multiline) {
    serialized = serialized.replace(/\n+$/g, '');
  }
  return serialized;
}
