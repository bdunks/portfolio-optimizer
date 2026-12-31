import { afterEach, expect, it, vi } from 'vitest';
import { createRenderer, ssrContextKey } from 'vue';
import type { Session } from '@/services/debug-reads';
import DebugRecording from './DebugRecording.vue';

const createNode = () => ({});
const noop = () => {};
const renderer = createRenderer({
  createElement: createNode,
  createText: createNode,
  createComment: createNode,
  insert: noop,
  remove: noop,
  setText: noop,
  setElementText: noop,
  patchProp: noop,
  parentNode: () => null,
  nextSibling: () => null,
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('checks on mount and focus but polls only while a recording is active', async () => {
  vi.useFakeTimers();
  const browser = new EventTarget();
  vi.stubGlobal('window', browser);
  let session: Session | null = null;
  const fetchStatus = vi.fn(() => Promise.resolve(Response.json({ active: session })));
  vi.stubGlobal('fetch', fetchStatus);
  // Vitest compiles the SFC for SSR; exercise its lifecycle without rendering its template.
  const app = renderer.createApp({ ...DebugRecording, render: () => null });
  app.provide(ssrContextKey, {});
  app.mount(createNode());

  try {
    await vi.advanceTimersByTimeAsync(9000);
    expect(fetchStatus).toHaveBeenCalledExactlyOnceWith('/api/v1/debug', expect.anything());

    session = { id: '1', name: 'Test', at: '', saved: 0, incomplete: false };
    browser.dispatchEvent(new Event('focus'));
    expect(fetchStatus).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(3000);
    expect(fetchStatus).toHaveBeenCalledTimes(3);

    session = null;
    await vi.advanceTimersByTimeAsync(9000);
    expect(fetchStatus).toHaveBeenCalledTimes(4);
  } finally {
    app.unmount();
  }

  browser.dispatchEvent(new Event('focus'));
  expect(fetchStatus).toHaveBeenCalledTimes(4);
});
