import React from 'react';
import { parseRichTextTokens } from '../lib/richText';

interface RichTextContentProps {
  text: string | null | undefined;
  preserveLineBreaks?: boolean;
  highlightClassName?: string;
}

/**
 * Safely renders sanitized inline formatting tokens (<b>, <i>, <u>, <mark>)
 * as native React elements without dangerouslySetInnerHTML.
 */
export function RichTextContent({
  text,
  preserveLineBreaks = false,
  highlightClassName = 'bg-[#E9C68D]/70 text-[#111111] px-1 py-[1px] rounded-[2px]',
}: RichTextContentProps) {
  const tokens = parseRichTextTokens(text);
  if (tokens.length === 0) return null;

  return (
    <>
      {tokens.map((token, idx) => {
        const lines = preserveLineBreaks ? token.text.split('\n') : [token.text];
        let content: React.ReactNode = lines.map((line, lineIdx) => (
          <React.Fragment key={lineIdx}>
            {line}
            {preserveLineBreaks && lineIdx < lines.length - 1 ? <br /> : null}
          </React.Fragment>
        ));

        if (token.highlight) {
          content = <mark className={highlightClassName}>{content}</mark>;
        }
        if (token.underline) {
          content = <u className="underline underline-offset-2">{content}</u>;
        }
        if (token.italic) {
          content = <em>{content}</em>;
        }
        if (token.bold) {
          content = <strong className="font-semibold">{content}</strong>;
        }

        return <React.Fragment key={idx}>{content}</React.Fragment>;
      })}
    </>
  );
}
