/**
 * Phase 2B.7.3 Real-Time SSE Event Stream & Dashboard Invalidation Test Suite
 *
 * Verifies:
 * 1. SSE Chunk Parser (parseSseChunk):
 *    - Standard events, multiple events in single chunk, fragmented cross-chunk buffers.
 *    - CRLF/LF line ending normalization.
 *    - Multi-line data accumulation.
 *    - Comments (:connected, :keepalive) ignored.
 *    - Resilient JSON parsing (preserves raw strings on invalid JSON).
 * 2. EventStreamClient Architecture & Security:
 *    - Strict Bearer token authorization header; ZERO tokens in URL query string.
 *    - Reconnect Last-Event-ID propagation.
 *    - HTTP 401 retry with force-refresh and loop prevention.
 *    - HTTP 403 authorization disconnect without retry loops.
 *    - Shared connection reference counting and 3-second grace period.
 *    - Event deduplication on duplicate IDs.
 *    - Event type and child_id filtering.
 * 3. Debounced Invalidator:
 *    - Coalesces rapid events within debounce window.
 *    - Cancel capability.
 * 4. Dashboard Invalidation Logic:
 *    - Matches selected learner ID vs non-matching learner ID.
 */

import { register } from 'node:module';
import assert from 'node:assert/strict';
import test from 'node:test';

register('./test_loader.mjs', import.meta.url);

const {
  parseSseChunk,
  EventStreamClient,
  EventStreamState,
  createDebouncedInvalidator,
} = await import('../src/services/eventStream.js');

// ── 1. SSE PARSER TESTS ──────────────────────────────────────────────────────

test('parseSseChunk: parses single complete event with event, data, id, and retry', () => {
  const chunk = 'event: learner_progress_updated\nid: evt-101\nretry: 5000\ndata: {"child_id":"child_1","accuracy":95}\n\n';
  const { events, remainder } = parseSseChunk(chunk);

  assert.equal(remainder, '');
  assert.equal(events.length, 1);
  assert.equal(events[0].event, 'learner_progress_updated');
  assert.equal(events[0].id, 'evt-101');
  assert.equal(events[0].retry, 5000);
  assert.deepEqual(events[0].data, { child_id: 'child_1', accuracy: 95 });
});

test('parseSseChunk: parses multiple events in a single chunk', () => {
  const chunk = [
    'event: learner_progress_updated',
    'id: evt-1',
    'data: {"child_id":"child_1"}',
    '',
    'event: learner_session_ended',
    'id: evt-2',
    'data: {"child_id":"child_2","reason":"COMPLETED"}',
    '',
    '',
  ].join('\n');

  const { events, remainder } = parseSseChunk(chunk);
  assert.equal(events.length, 2);
  assert.equal(events[0].id, 'evt-1');
  assert.equal(events[0].event, 'learner_progress_updated');
  assert.equal(events[1].id, 'evt-2');
  assert.equal(events[1].event, 'learner_session_ended');
  assert.equal(remainder, '');
});

test('parseSseChunk: handles chunk fragmentation across boundary splits', () => {
  // Event split right in the middle of data line
  const part1 = 'event: learner_progress_updated\nid: evt-split\ndata: {"child_id":"ch';
  const { events: events1, remainder: rem1 } = parseSseChunk(part1);
  assert.equal(events1.length, 0);
  assert.equal(rem1, part1);

  const part2 = 'ild_99","accuracy":88}\n\n';
  const { events: events2, remainder: rem2 } = parseSseChunk(part2, rem1);
  assert.equal(events2.length, 1);
  assert.equal(rem2, '');
  assert.equal(events2[0].id, 'evt-split');
  assert.deepEqual(events2[0].data, { child_id: 'child_99', accuracy: 88 });
});

test('parseSseChunk: normalizes Windows CRLF (\\r\\n) and standalone \\r line endings', () => {
  const chunk = 'event: ping\r\nid: evt-crlf\r\ndata: {"status":"ok"}\r\n\r\n';
  const { events, remainder } = parseSseChunk(chunk);

  assert.equal(remainder, '');
  assert.equal(events.length, 1);
  assert.equal(events[0].event, 'ping');
  assert.equal(events[0].id, 'evt-crlf');
  assert.deepEqual(events[0].data, { status: 'ok' });
});

test('parseSseChunk: concatenates multi-line data fields with \\n', () => {
  const chunk = 'event: note\ndata: Line 1\ndata: Line 2\ndata: Line 3\n\n';
  const { events } = parseSseChunk(chunk);

  assert.equal(events.length, 1);
  assert.equal(events[0].data, 'Line 1\nLine 2\nLine 3');
});

test('parseSseChunk: ignores SSE comment lines (:connected, :keepalive) without emitting events', () => {
  const chunk = ':connected to stream\n\n:keepalive\n\n';
  const { events, remainder } = parseSseChunk(chunk);

  assert.equal(events.length, 0);
  assert.equal(remainder, '');
});

test('parseSseChunk: preserves raw string data when JSON parsing fails without throwing', () => {
  const chunk = 'event: raw_event\ndata: {this is invalid json: definitely not valid}\n\n';
  const { events } = parseSseChunk(chunk);

  assert.equal(events.length, 1);
  assert.equal(events[0].event, 'raw_event');
  assert.equal(events[0].data, '{this is invalid json: definitely not valid}');
});

// ── 2. EVENT STREAM CLIENT & TOKEN SECURITY TESTS ─────────────────────────────

test('EventStreamClient: strictly passes Bearer token in Authorization header; NEVER in URL query', async () => {
  let capturedUrl = null;
  let capturedHeaders = null;

  const mockFetch = async (url, opts) => {
    capturedUrl = url;
    capturedHeaders = opts.headers;
    return {
      ok: true,
      status: 200,
      body: {
        getReader() {
          return {
            read: async () => ({ done: true, value: undefined }),
          };
        },
      },
    };
  };

  const client = new EventStreamClient({
    url: '/api/events/stream',
    getToken: async () => 'secret-test-firebase-id-token-12345',
    fetchFn: mockFetch,
  });

  const unsubscribe = client.subscribe(() => {});
  // Allow connect async to fire
  await new Promise((r) => setTimeout(r, 20));

  assert.ok(capturedUrl, 'Fetch must have been called');
  // Check URL query parameters: MUST NOT contain token
  const parsed = new URL(capturedUrl);
  assert.equal(parsed.searchParams.get('token'), null, 'URL search params must NEVER contain token');
  assert.equal(parsed.searchParams.get('access_token'), null);
  assert.equal(parsed.searchParams.get('auth'), null);
  assert.ok(!capturedUrl.includes('secret-test-firebase'), 'Raw URL must never contain token string');

  // Check Authorization header: MUST contain Bearer token
  assert.equal(
    capturedHeaders['Authorization'],
    'Bearer secret-test-firebase-id-token-12345',
    'Must send Bearer token in HTTP Authorization header'
  );
  assert.equal(capturedHeaders['Accept'], 'text/event-stream');

  unsubscribe();
  client.disconnect();
});

test('EventStreamClient: sends Last-Event-ID header when reconnecting after previous events', async () => {
  let capturedHeaders = null;
  const encoder = new TextEncoder();

  const mockFetch = async (url, opts) => {
    capturedHeaders = opts.headers;
    const chunk = encoder.encode('id: evt-previous-99\nevent: ping\ndata: {}\n\n');
    let emitted = false;
    return {
      ok: true,
      status: 200,
      body: {
        getReader() {
          return {
            read: async () => {
              if (!emitted) {
                emitted = true;
                return { done: false, value: chunk };
              }
              return { done: true, value: undefined };
            },
          };
        },
      },
    };
  };

  const client = new EventStreamClient({
    url: 'http://localhost/api/events/stream',
    getToken: async () => 'valid-token',
    fetchFn: mockFetch,
  });

  const unsubscribe = client.subscribe(() => {});
  await new Promise((r) => setTimeout(r, 40));

  assert.equal(client.lastEventId, 'evt-previous-99');

  // Trigger reconnect and verify Last-Event-ID is attached
  let secondHeaders = null;
  client.fetch = async (url, opts) => {
    secondHeaders = opts.headers;
    return {
      ok: true,
      status: 200,
      body: { getReader: () => ({ read: async () => ({ done: true, value: undefined }) }) },
    };
  };

  await client.connect();
  assert.equal(secondHeaders['Last-Event-ID'], 'evt-previous-99');

  unsubscribe();
  client.disconnect();
});

test('EventStreamClient: HTTP 401 triggers token force-refresh retry up to limit', async () => {
  let tokenCalls = [];
  let fetchCount = 0;

  const mockGetToken = async (forceRefresh) => {
    tokenCalls.push(forceRefresh);
    return `token-run-${tokenCalls.length}`;
  };

  const mockFetch = async () => {
    fetchCount++;
    return {
      ok: false,
      status: 401,
      statusText: 'Unauthorized',
    };
  };

  const client = new EventStreamClient({
    url: 'http://localhost/api/events/stream',
    getToken: mockGetToken,
    fetchFn: mockFetch,
  });

  const unsubscribe = client.subscribe(() => {});
  await new Promise((r) => setTimeout(r, 50));

  // Should have attempted force-refresh (forceRefresh: true) on 401
  assert.ok(tokenCalls.length >= 2, 'Should request refreshed token on 401');
  assert.equal(tokenCalls[1], true, 'Second call must pass forceRefresh=true');
  assert.ok(fetchCount <= 3, 'Must not enter infinite retry loop on persistent 401');

  unsubscribe();
  client.disconnect();
});

test('EventStreamClient: HTTP 403 halts immediately with STOPPED state without retry storming', async () => {
  let fetchAttempts = 0;

  const mockFetch = async () => {
    fetchAttempts++;
    return {
      ok: false,
      status: 403,
      statusText: 'Forbidden',
    };
  };

  const client = new EventStreamClient({
    url: 'http://localhost/api/events/stream',
    getToken: async () => 'child-or-unauthorized-token',
    fetchFn: mockFetch,
  });

  const unsubscribe = client.subscribe(() => {});
  await new Promise((r) => setTimeout(r, 50));

  assert.equal(fetchAttempts, 1, 'HTTP 403 must NOT retry');
  assert.equal(client.state, EventStreamState.STOPPED, 'State must transition to STOPPED on 403');

  unsubscribe();
  client.disconnect();
});

test('EventStreamClient: shared reference-counted singleton connection and graceful disconnect', async () => {
  let connectCount = 0;

  const mockFetch = async () => {
    connectCount++;
    return {
      ok: true,
      status: 200,
      body: {
        getReader() {
          return {
            read: async () => new Promise(() => {}), // Keep connection hanging open
          };
        },
      },
    };
  };

  const client = new EventStreamClient({
    url: 'http://localhost/api/events/stream',
    getToken: async () => 'valid-token',
    fetchFn: mockFetch,
  });

  // Subscriber 1 attaches
  const unsub1 = client.subscribe(() => {});
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(connectCount, 1, 'First subscriber initiates connection');

  // Subscriber 2 attaches to same client
  const unsub2 = client.subscribe(() => {});
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(connectCount, 1, 'Second subscriber reuses shared active connection');

  // Subscriber 1 unmounts
  unsub1();
  assert.ok(client.state === EventStreamState.CONNECTING || client.state === EventStreamState.CONNECTED);
  assert.equal(client.disconnectTimer, null, 'No disconnect timer when subscribers remain');

  // Subscriber 2 unmounts — disconnect grace period starts
  unsub2();
  assert.ok(client.disconnectTimer !== null, 'Disconnect grace timer started');

  // Subscriber 3 arrives during grace period — cancels pending disconnect
  const unsub3 = client.subscribe(() => {});
  assert.equal(client.disconnectTimer, null, 'Pending disconnect cancelled on new subscriber');

  unsub3();
  client.disconnect();
});

test('EventStreamClient: deduplicates events with duplicate IDs', async () => {
  const encoder = new TextEncoder();
  const received = [];

  const streamPayload = [
    'id: evt-dup-1\nevent: learner_progress_updated\ndata: {"count":1}\n\n',
    'id: evt-dup-1\nevent: learner_progress_updated\ndata: {"count":1}\n\n', // DUPLICATE
    'id: evt-dup-2\nevent: learner_progress_updated\ndata: {"count":2}\n\n',
  ].join('');

  const mockFetch = async () => {
    let sent = false;
    return {
      ok: true,
      status: 200,
      body: {
        getReader() {
          return {
            read: async () => {
              if (!sent) {
                sent = true;
                return { done: false, value: encoder.encode(streamPayload) };
              }
              return { done: true, value: undefined };
            },
          };
        },
      },
    };
  };

  const client = new EventStreamClient({
    url: 'http://localhost/api/events/stream',
    getToken: async () => 'valid-token',
    fetchFn: mockFetch,
  });

  const unsubscribe = client.subscribe((evt) => received.push(evt));
  await new Promise((r) => setTimeout(r, 40));

  assert.equal(received.length, 2, 'Must discard duplicate event with identical ID');
  assert.equal(received[0].id, 'evt-dup-1');
  assert.equal(received[1].id, 'evt-dup-2');

  unsubscribe();
  client.disconnect();
});

test('EventStreamClient: filters events by eventTypes and childId', async () => {
  const encoder = new TextEncoder();
  const matchedEvents = [];

  const streamPayload = [
    'id: e1\nevent: learner_progress_updated\ndata: {"child_id":"child_A","score":10}\n\n',
    'id: e2\nevent: other_event\ndata: {"child_id":"child_A"}\n\n',
    'id: e3\nevent: learner_progress_updated\ndata: {"child_id":"child_B","score":20}\n\n',
    'id: e4\nevent: learner_session_ended\ndata: {"child_id":"child_A"}\n\n',
  ].join('');

  const mockFetch = async () => {
    let sent = false;
    return {
      ok: true,
      status: 200,
      body: {
        getReader() {
          return {
            read: async () => {
              if (!sent) {
                sent = true;
                return { done: false, value: encoder.encode(streamPayload) };
              }
              return { done: true, value: undefined };
            },
          };
        },
      },
    };
  };

  const client = new EventStreamClient({
    url: 'http://localhost/api/events/stream',
    getToken: async () => 'valid-token',
    fetchFn: mockFetch,
  });

  // Subscribe only to learner_progress_updated for child_A
  const unsubscribe = client.subscribe(
    (evt) => matchedEvents.push(evt),
    { eventTypes: ['learner_progress_updated'], childId: 'child_A' }
  );

  await new Promise((r) => setTimeout(r, 40));

  assert.equal(matchedEvents.length, 1);
  assert.equal(matchedEvents[0].id, 'e1');
  assert.deepEqual(matchedEvents[0].data, { child_id: 'child_A', score: 10 });

  unsubscribe();
  client.disconnect();
});

// ── 3. DEBOUNCED INVALIDATOR TESTS ───────────────────────────────────────────

test('createDebouncedInvalidator: collapses rapid burst of invocations into 1 execution', async () => {
  let executions = 0;
  let lastArg = null;

  const debounced = createDebouncedInvalidator((arg) => {
    executions++;
    lastArg = arg;
  }, 50);

  debounced('call 1');
  debounced('call 2');
  debounced('call 3');
  debounced('final call');

  assert.equal(executions, 0, 'Should not execute synchronously');

  await new Promise((r) => setTimeout(r, 80));

  assert.equal(executions, 1, 'Should execute exactly once after delay');
  assert.equal(lastArg, 'final call', 'Should pass latest arguments');
});

test('createDebouncedInvalidator: cancel() prevents pending execution', async () => {
  let executed = false;

  const debounced = createDebouncedInvalidator(() => {
    executed = true;
  }, 50);

  debounced();
  debounced.cancel();

  await new Promise((r) => setTimeout(r, 80));
  assert.equal(executed, false, 'Cancelled debounced call must not execute');
});

// ── 4. DASHBOARD INTEGRATION PATTERN TESTS ───────────────────────────────────

test('Dashboard Real-Time Invalidation: triggers refresh on matching child_id and ignores mismatch', async () => {
  let teacherRefreshCalls = 0;
  let lastRefreshedChildId = null;

  const selectedChild = { child_id: 'child_target_42' };

  // Dashboard invalidator simulating TeacherDashboard / TherapistDashboard / ParentDashboard logic
  const invalidator = createDebouncedInvalidator((childId) => {
    teacherRefreshCalls++;
    lastRefreshedChildId = childId;
  }, 30);

  const handleStreamEvent = (event) => {
    const type = event?.event;
    if (type !== 'learner_progress_updated' && type !== 'learner_session_ended') {
      return;
    }
    const eventChildId = event.data?.child_id;
    if (!eventChildId || eventChildId === selectedChild.child_id) {
      invalidator(eventChildId);
    }
  };

  // Event for a DIFFERENT learner: should NOT trigger invalidator
  handleStreamEvent({
    event: 'learner_progress_updated',
    data: { child_id: 'child_unrelated_99', accuracy: 80 },
  });

  await new Promise((r) => setTimeout(r, 50));
  assert.equal(teacherRefreshCalls, 0, 'Must ignore events for different learners');

  // Event for the SELECTED learner: SHOULD trigger invalidator
  handleStreamEvent({
    event: 'learner_progress_updated',
    data: { child_id: 'child_target_42', accuracy: 92 },
  });

  await new Promise((r) => setTimeout(r, 50));
  assert.equal(teacherRefreshCalls, 1, 'Must refresh when matching learner event arrives');
  assert.equal(lastRefreshedChildId, 'child_target_42');

  // Session ended event for the SELECTED learner: SHOULD trigger invalidator
  handleStreamEvent({
    event: 'learner_session_ended',
    data: { child_id: 'child_target_42', status: 'COMPLETED' },
  });

  await new Promise((r) => setTimeout(r, 50));
  assert.equal(teacherRefreshCalls, 2, 'Must refresh when session ended event arrives');

  invalidator.cancel();
});

test('EventStreamClient: dispatches stream_reconnected event upon recovering from a reconnection gap', async () => {
  let streamCount = 0;
  const dispatchedEvents = [];

  const mockFetch = async () => {
    streamCount++;
    if (streamCount === 1) {
      // First connection ends abruptly (EOF)
      return {
        ok: true,
        status: 200,
        body: {
          getReader() {
            let readCount = 0;
            return {
              read: async () => {
                if (readCount === 0) {
                  readCount++;
                  return { done: true, value: undefined };
                }
                return { done: true, value: undefined };
              },
            };
          },
        },
      };
    }
    // Second connection (reconnect) stays open
    return {
      ok: true,
      status: 200,
      body: {
        getReader() {
          return {
            read: async () => new Promise(() => {}),
          };
        },
      },
    };
  };

  const client = new EventStreamClient({
    url: 'http://localhost/api/events/stream',
    getToken: async () => 'valid-token',
    fetchFn: mockFetch,
  });

  const unsubscribe = client.subscribe((evt) => {
    dispatchedEvents.push(evt);
  });

  // Wait for initial connection, EOF termination, and subsequent reconnect (1000ms + up to 500ms jitter)
  await new Promise((r) => setTimeout(r, 1800));

  assert.ok(streamCount >= 2, 'Must attempt reconnection after EOF termination');
  const reconnectedEvt = dispatchedEvents.find((e) => e.event === 'stream_reconnected');
  assert.ok(reconnectedEvt, 'Must emit stream_reconnected event on recovery');

  unsubscribe();
  client.disconnect();
});

test('Dashboard Real-Time Invalidation: refreshes authoritative report upon stream_reconnected event', async () => {
  let refreshCalls = 0;
  const invalidator = createDebouncedInvalidator(() => {
    refreshCalls++;
  }, 20);

  const handleStreamEvent = (event) => {
    const type = event?.event;
    if (
      type !== 'learner_progress_updated' &&
      type !== 'learner_session_ended' &&
      type !== 'stream_reconnected'
    ) {
      return;
    }
    const eventChildId = event.data?.child_id;
    if (!eventChildId || eventChildId === 'child_target') {
      invalidator();
    }
  };

  handleStreamEvent({
    event: 'stream_reconnected',
    data: { timestamp: new Date().toISOString() },
  });

  await new Promise((r) => setTimeout(r, 50));
  assert.equal(refreshCalls, 1, 'Must trigger debounced refresh after stream_reconnected');
  invalidator.cancel();
});
