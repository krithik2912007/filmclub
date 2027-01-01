import test from 'node:test';
import assert from 'node:assert/strict';

import {
  hasRichTextMarkup,
  parseRichTextTokens,
  stripRichTextTags,
} from '../src/lib/richText.ts';
import {
  DESKTOP_BACKDROP_MEDIA_QUERY,
  MOBILE_BACKDROP_MEDIA_QUERY,
  resolveResponsiveBackdropSources,
} from '../src/lib/backdrop.ts';

test('parseRichTextTokens handles plain text, literal & and < characters, and empty strings', () => {
  assert.deepEqual(parseRichTextTokens(''), []);
  assert.deepEqual(parseRichTextTokens(null), []);
  assert.deepEqual(parseRichTextTokens('A & B runtime < 15 mins'), [
    {
      text: 'A & B runtime < 15 mins',
      bold: false,
      italic: false,
      underline: false,
      highlight: false,
    },
  ]);
});

test('parseRichTextTokens parses nested canonical and alias inline formatting tags', () => {
  const input = 'Start <b>bold <mark><i>key</i> & bright</mark></b> <u>end</u>';
  const tokens = parseRichTextTokens(input);
  assert.deepEqual(tokens, [
    { text: 'Start ', bold: false, italic: false, underline: false, highlight: false },
    { text: 'bold ', bold: true, italic: false, underline: false, highlight: false },
    { text: 'key', bold: true, italic: true, underline: false, highlight: true },
    { text: ' & bright', bold: true, italic: false, underline: false, highlight: true },
    { text: ' ', bold: false, italic: false, underline: false, highlight: false },
    { text: 'end', bold: false, italic: false, underline: true, highlight: false },
  ]);

  assert.equal(stripRichTextTags(input), 'Start bold key & bright end');
  assert.equal(hasRichTextMarkup(input), true);
  assert.equal(hasRichTextMarkup('Plain editorial text & numbers < 5'), false);
});

test('parseRichTextTokens merges adjacent tokens with identical styles and handles strong/em aliases', () => {
  const tokens = parseRichTextTokens('<strong>A</strong><b>B</b> <em>C</em><i>D</i>');
  assert.deepEqual(tokens, [
    { text: 'AB', bold: true, italic: false, underline: false, highlight: false },
    { text: ' ', bold: false, italic: false, underline: false, highlight: false },
    { text: 'CD', bold: false, italic: true, underline: false, highlight: false },
  ]);
});

test('parseRichTextTokens does not execute or corrupt unknown tags', () => {
  const tokens = parseRichTextTokens('Check <b><script>alert(1)</script>ok</b>');
  assert.equal(stripRichTextTags('Check <b><script>alert(1)</script>ok</b>'), 'Check <script>alert(1)</script>ok');
  assert.equal(tokens[1].bold, true);
});

test('resolveResponsiveBackdropSources handles both, missing-variant sibling fallback, and static fallback', () => {
  const both = resolveResponsiveBackdropSources({
    desktopUrl: 'https://cdn.example/desk.webp',
    mobileUrl: 'https://cdn.example/mob.webp',
    fallbackUrl: '/stage-bg.webp',
  });
  assert.equal(both.desktopSrc, 'https://cdn.example/desk.webp');
  assert.equal(both.mobileSrc, 'https://cdn.example/mob.webp');
  assert.equal(both.hasAny, true);
  assert.equal(both.hasDistinctMobile, true);

  const desktopOnly = resolveResponsiveBackdropSources({
    desktopUrl: 'https://cdn.example/desk.webp',
    mobileUrl: null,
    fallbackUrl: '/stage-bg.webp',
  });
  assert.equal(desktopOnly.desktopSrc, 'https://cdn.example/desk.webp');
  assert.equal(desktopOnly.mobileSrc, 'https://cdn.example/desk.webp');
  assert.equal(desktopOnly.hasDistinctMobile, false);

  const mobileOnly = resolveResponsiveBackdropSources({
    desktopUrl: '',
    mobileUrl: 'https://cdn.example/mob.webp',
    fallbackUrl: '/stage-bg.webp',
  });
  assert.equal(mobileOnly.desktopSrc, 'https://cdn.example/mob.webp');
  assert.equal(mobileOnly.mobileSrc, 'https://cdn.example/mob.webp');
  assert.equal(mobileOnly.hasDistinctMobile, false);

  const noneWithFallback = resolveResponsiveBackdropSources({
    desktopUrl: null,
    mobileUrl: null,
    fallbackUrl: '/stage-bg.webp',
  });
  assert.equal(noneWithFallback.desktopSrc, '/stage-bg.webp');
  assert.equal(noneWithFallback.mobileSrc, '/stage-bg.webp');
  assert.equal(noneWithFallback.hasAny, true);

  const noneAtAll = resolveResponsiveBackdropSources({
    desktopUrl: null,
    mobileUrl: null,
    fallbackUrl: null,
  });
  assert.equal(noneAtAll.hasAny, false);
  assert.equal(noneAtAll.defaultSrc, null);
});

test('responsive backdrop media queries cover mobile portrait and short mobile landscape', () => {
  assert.match(MOBILE_BACKDROP_MEDIA_QUERY, /max-width:\s*767px/);
  assert.match(MOBILE_BACKDROP_MEDIA_QUERY, /orientation:\s*landscape/);
  assert.match(MOBILE_BACKDROP_MEDIA_QUERY, /max-height:\s*560px/);
  assert.match(DESKTOP_BACKDROP_MEDIA_QUERY, /min-width:\s*768px/);
});
