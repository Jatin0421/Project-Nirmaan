/**
 * Authenticated Real-Time EventStream Service — Project Nirmaan (Phase 2B.7.3)
 *
 * Implements W3C-compliant Server-Sent Events (SSE) streaming over Fetch API
 * with ReadableStream to support standard `Authorization: Bearer <token>` headers
 * (native EventSource does not support custom headers without exposing tokens in URLs).
 *
 * Architecture & Guarantees:
 * 1. Strict Token Security:
 *    - Never exposes Firebase ID tokens in URL query strings.
 *    - Tokens are passed exclusively via HTTP Authorization header.
 * 2. Shared Single Connection:
 *    - Reference-counted singleton manager shares one active SSE stream across
 *      multiple dashboard components, preventing duplicate connection overhead.
 * 3. Resilient Parsing:
 *    - Handles chunk fragmentation, CRLF/LF line endings, multiple events per chunk,
 *      comments (:connected, :keepalive), and malformed payloads without crashing.
 * 4. Automatic Exponential Backoff:
 *    - Handles network drops, server restarts, and offline recovery with jitter.
 *    - Controlled token force-refresh on HTTP 401 with loop protection.
 * 5. Data Minimization:
 *    - Treats notification payloads strictly as invalidation signals, prompting
 *      dashboards to re-fetch authoritative data via existing protected endpoints.
 */

import { useEffect, useRef } from 'react';
import { getFirebaseIdToken } from './firebase';
import { getAuthToken } from './api';

export const EventStreamState = Object.freeze({
  STOPPED: 'STOPPED',
  CONNECTING: 'CONNECTING',
  CONNECTED: 'CONNECTED',
  RECONNECTING: 'RECONNECTING',
  OFFLINE: 'OFFLINE',
});

const DEFAULT_STREAM_URL = import.meta.env?.VITE_API_BASE_URL
  ? `${import.meta.env.VITE_API_BASE_URL.replace(/\/+$/, '')}/events/stream`
  : '/api/events/stream';
const INITIAL_RETRY_DELAY_MS = 1000;
const MAX_RETRY_DELAY_MS = 30000;
const RETRY_MULTIPLIER = 1.5;
const JITTER_MAX_MS = 500;
const DISCONNECT_GRACE_PERIOD_MS = 3000;
const MAX_DEDUP_EVENT_IDS = 200;

/**
 * Pure SSE line/chunk parser.
 * Accumulates buffer text and yields parsed event objects.
 *
 * @param {string} rawChunk - Incoming UTF-8 text chunk
 * @param {string} previousRemainder - Leftover incomplete text from preceding chunk
 * @returns {{ events: Array<{ event: string, data: any, id?: string, retry?: number }>, remainder: string }}
 */
export function parseSseChunk(rawChunk, previousRemainder = '') {
  const text = previousRemainder + rawChunk;
  // Normalize Windows CRLF to LF
  const normalized = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n');

  const events = [];
  let currentEvent = { event: 'message', data: '', id: undefined, retry: undefined };
  let hasFields = false;

  // Split on double newline which delimits SSE event blocks
  const parts = normalized.split('\n\n');
  const remainder = parts.pop() || '';

  for (const block of parts) {
    if (!block.trim()) continue;

    const lines = block.split('\n');
    currentEvent = { event: 'message', data: '', id: undefined, retry: undefined };
    hasFields = false;
    const dataLines = [];

    for (const line of lines) {
      if (line.startsWith(':')) {
        // SSE Comment line (e.g. :connected or :keepalive)
        continue;
      }

      const colonIdx = line.indexOf(':');
      let field = line;
      let value = '';

      if (colonIdx !== -1) {
        field = line.slice(0, colonIdx).trim();
        value = line.slice(colonIdx + 1);
        if (value.startsWith(' ')) {
          value = value.slice(1);
        }
      }

      if (field === 'event') {
        currentEvent.event = value.trim();
        hasFields = true;
      } else if (field === 'data') {
        dataLines.push(value);
        hasFields = true;
      } else if (field === 'id') {
        currentEvent.id = value.trim();
        hasFields = true;
      } else if (field === 'retry') {
        const parsedRetry = parseInt(value.trim(), 10);
        if (!isNaN(parsedRetry) && parsedRetry > 0) {
          currentEvent.retry = parsedRetry;
          hasFields = true;
        }
      }
    }

    if (hasFields) {
      const rawData = dataLines.join('\n');
      let parsedData = rawData;
      if (rawData && (rawData.startsWith('{') || rawData.startsWith('['))) {
        try {
          parsedData = JSON.parse(rawData);
        } catch (_) {
          // Keep raw string if JSON parsing fails; do not crash the stream
        }
      }
      currentEvent.data = parsedData;
      events.push(currentEvent);
    }
  }

  return { events, remainder };
}

/**
 * Shared, reference-counted SSE client manager.
 */
export class EventStreamClient {
  constructor({
    url = DEFAULT_STREAM_URL,
    getToken = null,
    fetchFn = typeof fetch !== 'undefined' ? fetch : null,
  } = {}) {
    this.url = url;
    this.getToken = getToken || this._defaultGetToken.bind(this);
    this.fetch = fetchFn;

    this.state = EventStreamState.STOPPED;
    this.listeners = new Set();
    this.stateListeners = new Set();
    this.recentEventIds = [];
    this.seenIdsSet = new Set();

    this.abortController = null;
    this.reconnectTimer = null;
    this.disconnectTimer = null;
    this.retryDelay = INITIAL_RETRY_DELAY_MS;
    this.serverRetryDirective = null;
    this.lastEventId = null;
    this.auth401RetryCount = 0;

    this._bindWindowListeners();
  }

  async _defaultGetToken(forceRefresh = false) {
    try {
      const fbToken = await getFirebaseIdToken(forceRefresh);
      if (fbToken) return fbToken;
    } catch (_) {}
    return getAuthToken();
  }

  _bindWindowListeners() {
    if (typeof window === 'undefined') return;

    if (window.addEventListener) {
      window.addEventListener('online', () => this._handleOnline());
      window.addEventListener('offline', () => this._handleOffline());
    }
    if (typeof document !== 'undefined' && document.addEventListener) {
      document.addEventListener('visibilitychange', () => this._handleVisibilityChange());
    }
  }

  _setState(newState) {
    if (this.state === newState) return;
    this.state = newState;
    for (const listener of this.stateListeners) {
      try {
        listener(newState);
      } catch (err) {
        console.warn('[EventStream] State listener error:', err);
      }
    }
  }

  /**
   * Subscribe a component or callback to stream events.
   * Automatically connects when the first subscriber registers.
   *
   * @param {Function} callback - (event) => void
   * @param {Object} [filter] - Optional { eventTypes?: string[], childId?: string }
   * @returns {Function} unsubscribe function
   */
  subscribe(callback, filter = null) {
    if (typeof callback !== 'function') {
      throw new Error('Subscriber callback must be a function');
    }

    // Cancel pending graceful disconnect if a new subscriber arrives
    if (this.disconnectTimer) {
      clearTimeout(this.disconnectTimer);
      this.disconnectTimer = null;
    }

    const entry = { callback, filter };
    this.listeners.add(entry);

    if (this.state === EventStreamState.STOPPED || this.state === EventStreamState.OFFLINE) {
      this.connect();
    }

    return () => {
      this.listeners.delete(entry);
      if (this.listeners.size === 0) {
        this._scheduleGracefulDisconnect();
      }
    };
  }

  /**
   * Subscribe to connection state changes.
   */
  onStateChange(callback) {
    if (typeof callback !== 'function') return () => {};
    this.stateListeners.add(callback);
    callback(this.state);
    return () => this.stateListeners.delete(callback);
  }

  _scheduleGracefulDisconnect() {
    if (this.disconnectTimer) clearTimeout(this.disconnectTimer);
    this.disconnectTimer = setTimeout(() => {
      this.disconnectTimer = null;
      if (this.listeners.size === 0) {
        this.disconnect();
      }
    }, DISCONNECT_GRACE_PERIOD_MS);
  }

  /**
   * Connect to the SSE stream using Fetch with Bearer authorization header.
   */
  async connect() {
    if (this.state === EventStreamState.CONNECTING || this.state === EventStreamState.CONNECTED) {
      return;
    }

    const wasReconnecting = this.state === EventStreamState.RECONNECTING;

    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }

    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      this._setState(EventStreamState.OFFLINE);
      return;
    }

    this._setState(EventStreamState.CONNECTING);

    let token = null;
    try {
      token = await this.getToken(this.auth401RetryCount > 0);
    } catch (err) {
      console.warn('[EventStream] Failed to acquire authentication token:', err);
    }

    if (!token) {
      this._setState(EventStreamState.STOPPED);
      this._scheduleReconnect();
      return;
    }

    this.abortController = new AbortController();
    const headers = {
      Authorization: `Bearer ${token}`,
      Accept: 'text/event-stream',
      'Cache-Control': 'no-cache',
    };
    if (this.lastEventId) {
      headers['Last-Event-ID'] = this.lastEventId;
    }

    let targetUrl = this.url;
    if (typeof targetUrl === 'string' && targetUrl.startsWith('/')) {
      if (typeof window !== 'undefined' && window.location && typeof window.location.origin === 'string' && window.location.origin) {
        targetUrl = this.url;
      } else if (typeof window !== 'undefined' && window.location?.href) {
        try {
          const origin = new URL(window.location.href).origin;
          targetUrl = `${origin}${this.url}`;
        } catch (_) {
          targetUrl = `http://localhost${this.url}`;
        }
      } else {
        targetUrl = `http://localhost${this.url}`;
      }
    }

    try {
      const response = await this.fetch(targetUrl, {
        method: 'GET',
        headers,
        signal: this.abortController.signal,
      });

      if (!response.ok) {
        if (response.status === 401) {
          console.warn('[EventStream] 401 Unauthorized from SSE stream. Refreshing credentials...');
          this.auth401RetryCount += 1;
          if (this.auth401RetryCount <= 2) {
            this._setState(EventStreamState.RECONNECTING);
            this.connect();
            return;
          }
          this._setState(EventStreamState.STOPPED);
          return;
        }

        if (response.status === 403) {
          console.warn('[EventStream] 403 Forbidden. Current role or account unauthorized for event stream.');
          this.disconnect();
          return;
        }

        throw new Error(`SSE stream HTTP error ${response.status}`);
      }

      this.auth401RetryCount = 0;
      this.retryDelay = INITIAL_RETRY_DELAY_MS;
      this._setState(EventStreamState.CONNECTED);

      // Phase 2B.7.4: When recovering from a reconnection gap, trigger cache invalidation
      // so subscribed dashboards re-fetch authoritative data via protected REST endpoints.
      if (wasReconnecting) {
        this._dispatch({
          event: 'stream_reconnected',
          data: { timestamp: new Date().toISOString() },
        });
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let remainder = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        const chunk = decoder.decode(value, { stream: true });
        const parsed = parseSseChunk(chunk, remainder);
        remainder = parsed.remainder;

        for (const evt of parsed.events) {
          this._dispatch(evt);
        }
      }

      // Stream closed cleanly by server
      if (this.state === EventStreamState.CONNECTED) {
        this._scheduleReconnect();
      }
    } catch (err) {
      if (err.name === 'AbortError') {
        // Intended abort; do nothing
        return;
      }
      console.warn('[EventStream] Stream read error:', err.message || err);
      this._scheduleReconnect();
    }
  }

  _dispatch(event) {
    if (!event || !event.event) return;

    if (event.retry) {
      this.serverRetryDirective = event.retry;
    }

    if (event.id) {
      this.lastEventId = event.id;
      if (this.seenIdsSet.has(event.id)) {
        return; // Suppress duplicate event
      }
      this.seenIdsSet.add(event.id);
      this.recentEventIds.push(event.id);
      if (this.recentEventIds.length > MAX_DEDUP_EVENT_IDS) {
        const evicted = this.recentEventIds.shift();
        this.seenIdsSet.delete(evicted);
      }
    }

    for (const { callback, filter } of this.listeners) {
      if (filter) {
        if (filter.eventTypes && !filter.eventTypes.includes(event.event)) {
          continue;
        }
        if (filter.childId && event.data && event.data.child_id && event.data.child_id !== filter.childId) {
          continue;
        }
      }

      try {
        callback(event);
      } catch (err) {
        console.warn('[EventStream] Listener dispatch error:', err);
      }
    }
  }

  _scheduleReconnect() {
    if (this.state === EventStreamState.STOPPED) return;
    if (this.listeners.size === 0) {
      this._setState(EventStreamState.STOPPED);
      return;
    }

    this._setState(EventStreamState.RECONNECTING);

    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);

    const baseDelay = this.serverRetryDirective || this.retryDelay;
    const jitter = Math.floor(Math.random() * JITTER_MAX_MS);
    const delay = Math.min(MAX_RETRY_DELAY_MS, baseDelay + jitter);

    this.retryDelay = Math.min(MAX_RETRY_DELAY_MS, Math.floor(this.retryDelay * RETRY_MULTIPLIER));

    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }

  _handleOnline() {
    if (this.state === EventStreamState.OFFLINE || this.state === EventStreamState.STOPPED) {
      this.retryDelay = INITIAL_RETRY_DELAY_MS;
      if (this.listeners.size > 0) {
        this.connect();
      }
    }
  }

  _handleOffline() {
    if (this.abortController) {
      this.abortController.abort();
      this.abortController = null;
    }
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this._setState(EventStreamState.OFFLINE);
  }

  _handleVisibilityChange() {
    if (typeof document === 'undefined') return;
    if (document.visibilityState === 'visible') {
      if (this.listeners.size > 0 && this.state !== EventStreamState.CONNECTED) {
        this.retryDelay = INITIAL_RETRY_DELAY_MS;
        this.connect();
      }
    }
  }

  /**
   * Stop stream connection cleanly and reset listeners (e.g. on user logout).
   */
  disconnect() {
    if (this.disconnectTimer) {
      clearTimeout(this.disconnectTimer);
      this.disconnectTimer = null;
    }
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.abortController) {
      this.abortController.abort();
      this.abortController = null;
    }
    this.auth401RetryCount = 0;
    this.retryDelay = INITIAL_RETRY_DELAY_MS;
    this._setState(EventStreamState.STOPPED);
  }
}

/**
 * Shared singleton instance powering all frontend dashboards in the browser tab.
 */
export const eventStream = new EventStreamClient();

/**
 * Helper to create a debounced invalidation function preventing report-fetch storms.
 */
export function createDebouncedInvalidator(fn, delayMs = 300) {
  let timer = null;
  const debounced = (...args) => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      fn(...args);
    }, delayMs);
  };
  debounced.cancel = () => {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
  };
  return debounced;
}

/**
 * React Hook for dashboard real-time invalidation.
 *
 * @param {Object} options
 * @param {Function} options.onEvent - (event) => void
 * @param {string[]} [options.eventTypes] - Filter event types
 * @param {string} [options.childId] - Filter child_id
 * @param {boolean} [options.enabled] - Whether subscription is active
 */
export function useEventStream({
  onEvent,
  eventTypes = null,
  childId = null,
  enabled = true,
  client = eventStream,
} = {}) {
  const onEventRef = useRef(onEvent);
  onEventRef.current = onEvent;

  useEffect(() => {
    if (!enabled || typeof onEventRef.current !== 'function') return;

    const filter = {};
    if (eventTypes && Array.isArray(eventTypes)) filter.eventTypes = eventTypes;
    if (childId) filter.childId = childId;

    const unsubscribe = client.subscribe((event) => {
      if (onEventRef.current) {
        onEventRef.current(event);
      }
    }, Object.keys(filter).length ? filter : null);

    return () => {
      unsubscribe();
    };
  }, [enabled, client, childId, JSON.stringify(eventTypes)]);
}
