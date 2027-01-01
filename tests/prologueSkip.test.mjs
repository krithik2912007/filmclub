import test from 'node:test';
import assert from 'node:assert/strict';

import {
  isPrologueSkipRequested,
  PROLOGUE_SESSION_KEY,
  shouldPlayPrologue,
} from '../src/features/prologue/usePrologueReadiness.ts';

function withMockWindow(search, sessionSeen, fn) {
  const prevWindow = globalThis.window;
  const store = new Map();
  if (sessionSeen) store.set(PROLOGUE_SESSION_KEY, '1');

  globalThis.window = {
    location: { search, pathname: '/', hash: '' },
    matchMedia: () => ({ matches: false }),
    sessionStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, v),
    },
  };
  try {
    return fn();
  } finally {
    globalThis.window = prevWindow;
  }
}

test('isPrologueSkipRequested detects prologue=skip accurately', () => {
  assert.equal(isPrologueSkipRequested('?prologue=skip'), true);
  assert.equal(isPrologueSkipRequested('?foo=1&prologue=SKIP'), true);
  assert.equal(isPrologueSkipRequested('?prologue=1'), false);
  assert.equal(isPrologueSkipRequested(''), false);
});

test('shouldPlayPrologue returns false immediately for ?prologue=skip without depending on sessionStorage', () => {
  withMockWindow('?prologue=skip', false, () => {
    assert.equal(shouldPlayPrologue(), false);
  });
  withMockWindow('?prologue=skip&view=events', false, () => {
    assert.equal(shouldPlayPrologue(), false);
  });
});

test('shouldPlayPrologue preserves normal prologue and ?prologue=1 behavior', () => {
  withMockWindow('', false, () => {
    assert.equal(shouldPlayPrologue(), true);
  });
  withMockWindow('', true, () => {
    assert.equal(shouldPlayPrologue(), false);
  });
  withMockWindow('?prologue=1', true, () => {
    assert.equal(shouldPlayPrologue(), true);
  });
});
