import { useEffect, useRef, useState } from 'react';
import type React from 'react';
import { Bold, Eraser, Highlighter, Italic, Underline } from 'lucide-react';
import {
  richTextToEditorHtml,
  serializeEditorElement,
  stripRichTextTags,
} from '../lib/richText';

type FormatTag = 'B' | 'I' | 'U' | 'MARK';

interface ActiveFormats {
  bold: boolean;
  italic: boolean;
  underline: boolean;
  highlight: boolean;
}

const EMPTY_FORMATS: ActiveFormats = {
  bold: false,
  italic: false,
  underline: false,
  highlight: false,
};

interface RichTextEditorProps {
  value: string;
  onChange: (nextValue: string) => void;
  placeholder?: string;
  multiline?: boolean;
  minHeightClass?: string;
  inputClassName?: string;
  ariaLabel?: string;
  compactToolbar?: boolean;
  testId?: string;
}

function getAncestorFormatTag(node: Node | null, root: HTMLElement, tagName: FormatTag): HTMLElement | null {
  const aliases =
    tagName === 'B'
      ? new Set(['B', 'STRONG'])
      : tagName === 'I'
        ? new Set(['I', 'EM'])
        : new Set([tagName]);

  let current: Node | null = node;
  while (current && current !== root) {
    if (current.nodeType === Node.ELEMENT_NODE) {
      const el = current as HTMLElement;
      if (aliases.has(el.tagName.toUpperCase())) {
        return el;
      }
    }
    current = current.parentNode;
  }
  return null;
}

function detectActiveFormats(range: Range | null, root: HTMLElement): ActiveFormats {
  if (!range || !root.contains(range.commonAncestorContainer)) {
    return EMPTY_FORMATS;
  }
  const anchor = range.startContainer;
  return {
    bold: Boolean(getAncestorFormatTag(anchor, root, 'B')),
    italic: Boolean(getAncestorFormatTag(anchor, root, 'I')),
    underline: Boolean(getAncestorFormatTag(anchor, root, 'U')),
    highlight: Boolean(getAncestorFormatTag(anchor, root, 'MARK')),
  };
}

function unwrapTagElement(el: HTMLElement) {
  const parent = el.parentNode;
  if (!parent) return;
  while (el.firstChild) {
    parent.insertBefore(el.firstChild, el);
  }
  parent.removeChild(el);
}

function stripSpecificTagInSubtree(rootNode: Node, tagName: FormatTag) {
  if (!(rootNode instanceof HTMLElement || rootNode instanceof DocumentFragment)) return;
  const aliases =
    tagName === 'B'
      ? ['b', 'strong']
      : tagName === 'I'
        ? ['i', 'em']
        : [tagName.toLowerCase()];

  aliases.forEach((selector) => {
    const matches = Array.from(rootNode.querySelectorAll(selector));
    matches.forEach((node) => unwrapTagElement(node as HTMLElement));
  });
}

function toggleFormatOnRange(root: HTMLElement, range: Range, tagName: FormatTag) {
  const selection = window.getSelection();
  if (!selection) return;

  const existingStartTag = getAncestorFormatTag(range.startContainer, root, tagName);
  const existingEndTag = getAncestorFormatTag(range.endContainer, root, tagName);

  if (range.collapsed) {
    // When collapsed inside an active formatted tag, unwrap that formatted span cleanly.
    if (existingStartTag) {
      const targetRange = document.createRange();
      targetRange.selectNodeContents(existingStartTag);
      unwrapTagElement(existingStartTag);
      root.normalize();
      selection.removeAllRanges();
      selection.addRange(targetRange);
    }
    return;
  }

  // If the entire selection sits inside one matching tag, unwrap just the selected portion
  // or the full tag if it matches the selected text.
  if (existingStartTag && existingStartTag === existingEndTag) {
    const selectedText = range.toString();
    const tagText = existingStartTag.textContent ?? '';
    if (selectedText.trim() === tagText.trim()) {
      const wrapperRange = document.createRange();
      wrapperRange.selectNodeContents(existingStartTag);
      unwrapTagElement(existingStartTag);
      root.normalize();
      selection.removeAllRanges();
      selection.addRange(wrapperRange);
      return;
    }

    // Split the surrounding tag around the selected range cleanly.
    const afterRange = document.createRange();
    afterRange.setStart(range.endContainer, range.endOffset);
    afterRange.setEnd(existingStartTag, existingStartTag.childNodes.length);
    const afterFragment = afterRange.extractContents();

    const middleFragment = range.extractContents();
    stripSpecificTagInSubtree(middleFragment, tagName);

    const parent = existingStartTag.parentNode;
    if (parent) {
      const insertRef = existingStartTag.nextSibling;
      const insertedNodes: Node[] = [];
      while (middleFragment.firstChild) {
        const child = middleFragment.firstChild;
        insertedNodes.push(child);
        parent.insertBefore(child, insertRef);
      }

      if ((afterFragment.textContent ?? '').length > 0) {
        const trailingClone = document.createElement(existingStartTag.tagName.toLowerCase());
        trailingClone.appendChild(afterFragment);
        parent.insertBefore(trailingClone, insertRef);
      }

      if (!(existingStartTag.textContent ?? '').length) {
        parent.removeChild(existingStartTag);
      }

      if (insertedNodes.length > 0) {
        const nextRange = document.createRange();
        nextRange.setStartBefore(insertedNodes[0]);
        nextRange.setEndAfter(insertedNodes[insertedNodes.length - 1]);
        selection.removeAllRanges();
        selection.addRange(nextRange);
      }
      root.normalize();
    }
    return;
  }

  const fragment = range.extractContents();
  stripSpecificTagInSubtree(fragment, tagName);
  const wrapper = document.createElement(tagName.toLowerCase());
  wrapper.appendChild(fragment);
  range.insertNode(wrapper);
  root.normalize();

  const nextRange = document.createRange();
  nextRange.selectNodeContents(wrapper);
  selection.removeAllRanges();
  selection.addRange(nextRange);
}

function clearFormattingInRangeOrAll(root: HTMLElement, range: Range | null): boolean {
  if (!range || range.collapsed || !root.contains(range.commonAncestorContainer)) {
    return false;
  }
  const selection = window.getSelection();
  const text = range.toString();
  const textNode = document.createTextNode(text);
  range.deleteContents();
  range.insertNode(textNode);
  root.normalize();
  if (selection) {
    const nextRange = document.createRange();
    nextRange.selectNodeContents(textNode);
    selection.removeAllRanges();
    selection.addRange(nextRange);
  }
  return true;
}

/**
 * Lightweight editorial rich-text input supporting selection-aware Bold, Italic,
 * Underline, Highlight (<mark>), and Clear formatting while persisting plain
 * canonical strings when no formatting is applied.
 */
export function RichTextEditor({
  value,
  onChange,
  placeholder,
  multiline = false,
  minHeightClass = 'min-h-[38px]',
  inputClassName = '',
  ariaLabel,
  compactToolbar = false,
  testId,
}: RichTextEditorProps) {
  const editorRef = useRef<HTMLDivElement | null>(null);
  const savedRangeRef = useRef<Range | null>(null);
  const lastSerializedRef = useRef<string>(value);
  const [focused, setFocused] = useState(false);
  const [activeFormats, setActiveFormats] = useState<ActiveFormats>(EMPTY_FORMATS);

  useEffect(() => {
    const el = editorRef.current;
    if (!el) return;
    if (value !== lastSerializedRef.current) {
      el.innerHTML = richTextToEditorHtml(value, multiline);
      lastSerializedRef.current = value;
    }
  }, [value, multiline]);

  useEffect(() => {
    const el = editorRef.current;
    if (!el) return;
    el.innerHTML = richTextToEditorHtml(value, multiline);
    lastSerializedRef.current = value;
    // Initial hydration only; subsequent updates are synchronized by value diff effect.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const syncSelectionState = () => {
    const el = editorRef.current;
    const selection = window.getSelection();
    if (!el || !selection || selection.rangeCount === 0) return;
    const range = selection.getRangeAt(0);
    if (el.contains(range.commonAncestorContainer)) {
      savedRangeRef.current = range.cloneRange();
      setActiveFormats(detectActiveFormats(range, el));
    }
  };

  const emitChangeFromDom = () => {
    const el = editorRef.current;
    if (!el) return;
    const serialized = serializeEditorElement(el, multiline);
    lastSerializedRef.current = serialized;
    onChange(serialized);
    syncSelectionState();
  };

  const restoreRangeIntoEditor = (): Range | null => {
    const el = editorRef.current;
    if (!el) return null;
    el.focus();
    const selection = window.getSelection();
    if (!selection) return null;

    if (selection.rangeCount > 0) {
      const current = selection.getRangeAt(0);
      if (el.contains(current.commonAncestorContainer)) {
        return current;
      }
    }
    if (savedRangeRef.current && el.contains(savedRangeRef.current.commonAncestorContainer)) {
      selection.removeAllRanges();
      selection.addRange(savedRangeRef.current);
      return savedRangeRef.current;
    }
    return null;
  };

  const applyFormat = (tagName: FormatTag) => {
    const el = editorRef.current;
    if (!el) return;
    const range = restoreRangeIntoEditor();
    if (!range) return;
    toggleFormatOnRange(el, range, tagName);
    emitChangeFromDom();
  };

  const handleClearFormatting = () => {
    const el = editorRef.current;
    if (!el) return;
    const range = restoreRangeIntoEditor();
    const clearedSelection = clearFormattingInRangeOrAll(el, range);
    if (!clearedSelection) {
      const plain = stripRichTextTags(serializeEditorElement(el, multiline));
      el.innerHTML = richTextToEditorHtml(plain, multiline);
      lastSerializedRef.current = plain;
      onChange(plain);
      setActiveFormats(EMPTY_FORMATS);
      return;
    }
    emitChangeFromDom();
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLDivElement>) => {
    e.preventDefault();
    const raw = e.clipboardData.getData('text/plain');
    const clean = multiline ? raw : raw.replace(/[\r\n]+/g, ' ');
    const el = editorRef.current;
    const selection = window.getSelection();
    if (!el || !selection || selection.rangeCount === 0) return;
    const range = selection.getRangeAt(0);
    range.deleteContents();
    const textNode = document.createTextNode(clean);
    range.insertNode(textNode);
    const after = document.createRange();
    after.setStartAfter(textNode);
    after.collapse(true);
    selection.removeAllRanges();
    selection.addRange(after);
    emitChangeFromDom();
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey) {
      const key = e.key.toLowerCase();
      if (key === 'b') {
        e.preventDefault();
        applyFormat('B');
        return;
      }
      if (key === 'i') {
        e.preventDefault();
        applyFormat('I');
        return;
      }
      if (key === 'u') {
        e.preventDefault();
        applyFormat('U');
        return;
      }
    }

    if (!multiline && e.key === 'Enter') {
      e.preventDefault();
      return;
    }

    if (multiline && e.key === 'Enter') {
      e.preventDefault();
      const selection = window.getSelection();
      if (!selection || selection.rangeCount === 0) return;
      const range = selection.getRangeAt(0);
      range.deleteContents();
      const br = document.createElement('br');
      range.insertNode(br);
      // Ensure caret after trailing <br> in empty/end lines renders cleanly.
      const next = document.createRange();
      next.setStartAfter(br);
      next.collapse(true);
      selection.removeAllRanges();
      selection.addRange(next);
      emitChangeFromDom();
    }
  };

  const isEmpty = stripRichTextTags(value).trim().length === 0;

  return (
    <div
      className={`border transition-colors bg-white ${
        focused ? 'border-[#111111]' : 'border-[#111111]/25'
      }`}
    >
      <div
        className={`flex flex-wrap items-center justify-between gap-1 border-b border-[#111111]/12 bg-[#F3F2EE]/80 ${
          compactToolbar ? 'px-2 py-1' : 'px-2.5 py-1.5'
        }`}
      >
        <div className="flex flex-wrap items-center gap-1" role="toolbar" aria-label={ariaLabel ? `${ariaLabel} formatting` : 'Text formatting'}>
          <button
            type="button"
            title="Bold (select text)"
            onMouseDown={(e) => {
              e.preventDefault();
              applyFormat('B');
            }}
            className={`inline-flex items-center justify-center border px-1.5 py-0.5 text-[10px] font-mono transition-colors ${
              activeFormats.bold
                ? 'border-[#111111] bg-[#111111] text-[#F3F2EE]'
                : 'border-[#111111]/20 bg-white text-[#111111] hover:border-[#111111]'
            }`}
          >
            <Bold className="h-3 w-3" />
          </button>
          <button
            type="button"
            title="Italic (select text)"
            onMouseDown={(e) => {
              e.preventDefault();
              applyFormat('I');
            }}
            className={`inline-flex items-center justify-center border px-1.5 py-0.5 text-[10px] font-mono transition-colors ${
              activeFormats.italic
                ? 'border-[#111111] bg-[#111111] text-[#F3F2EE]'
                : 'border-[#111111]/20 bg-white text-[#111111] hover:border-[#111111]'
            }`}
          >
            <Italic className="h-3 w-3" />
          </button>
          <button
            type="button"
            title="Underline (select text)"
            onMouseDown={(e) => {
              e.preventDefault();
              applyFormat('U');
            }}
            className={`inline-flex items-center justify-center border px-1.5 py-0.5 text-[10px] font-mono transition-colors ${
              activeFormats.underline
                ? 'border-[#111111] bg-[#111111] text-[#F3F2EE]'
                : 'border-[#111111]/20 bg-white text-[#111111] hover:border-[#111111]'
            }`}
          >
            <Underline className="h-3 w-3" />
          </button>
          <button
            type="button"
            title="Highlight (select text)"
            onMouseDown={(e) => {
              e.preventDefault();
              applyFormat('MARK');
            }}
            className={`inline-flex items-center gap-1 border px-1.5 py-0.5 text-[10px] font-mono transition-colors ${
              activeFormats.highlight
                ? 'border-[#891A20] bg-[#E9C68D] text-[#111111]'
                : 'border-[#111111]/20 bg-white text-[#111111] hover:border-[#891A20]'
            }`}
          >
            <Highlighter className="h-3 w-3 text-[#891A20]" />
            {!compactToolbar && <span className="text-[9px] uppercase tracking-wider">Mark</span>}
          </button>
          <button
            type="button"
            title="Clear formatting (selection or entire field)"
            onMouseDown={(e) => {
              e.preventDefault();
              handleClearFormatting();
            }}
            className="inline-flex items-center gap-1 border border-[#111111]/20 bg-white px-1.5 py-0.5 text-[10px] font-mono text-[#111111]/70 hover:text-[#891A20] hover:border-[#891A20] transition-colors"
          >
            <Eraser className="h-3 w-3" />
            {!compactToolbar && <span className="text-[9px] uppercase tracking-wider">Clear</span>}
          </button>
        </div>
        {!compactToolbar && (
          <span className="text-[9px] font-mono uppercase tracking-wider text-[#111111]/45 hidden sm:inline">
            Select text to format
          </span>
        )}
      </div>

      <div className="relative">
        {isEmpty && placeholder && (
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 px-3 py-2 text-xs text-[#111111]/35 truncate"
          >
            {placeholder}
          </div>
        )}
        <div
          ref={editorRef}
          data-testid={testId}
          role="textbox"
          aria-label={ariaLabel}
          aria-multiline={multiline}
          contentEditable
          suppressContentEditableWarning
          onInput={emitChangeFromDom}
          onKeyUp={syncSelectionState}
          onMouseUp={syncSelectionState}
          onSelect={syncSelectionState}
          onFocus={() => {
            setFocused(true);
            syncSelectionState();
          }}
          onBlur={() => {
            setFocused(false);
            setActiveFormats(EMPTY_FORMATS);
            emitChangeFromDom();
          }}
          onPaste={handlePaste}
          onKeyDown={handleKeyDown}
          className={`w-full px-3 py-2 text-xs text-[#111111] outline-none [&_mark]:bg-[#E9C68D]/70 [&_mark]:text-[#111111] [&_mark]:px-1 [&_mark]:rounded-[2px] [&_b]:font-semibold [&_strong]:font-semibold [&_u]:underline [&_u]:underline-offset-2 ${minHeightClass} ${inputClassName}`}
        />
      </div>
    </div>
  );
}
