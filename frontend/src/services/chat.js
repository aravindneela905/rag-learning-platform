import { getAccessToken } from './auth.js';

const CHAT_API = '/api/v1/chat';
const SESSION_STORAGE_PREFIX = 'rag_learning_platform_chat_session:';

export class ChatApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = 'ChatApiError';
    this.status = status;
  }
}

async function request(path, options = {}) {
  const token = getAccessToken();
  if (!token) {
    throw new ChatApiError('Your session has expired. Please sign in again.', 401);
  }

  let response;
  try {
    response = await fetch(path, {
      ...options,
      headers: {
        'Content-Type': 'application/json',
        ...options.headers,
        Authorization: `Bearer ${token}`,
      },
    });
  } catch {
    throw new ChatApiError('Could not reach the server. Check that the backend is running.');
  }

  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const message = typeof body?.detail === 'string'
      ? body.detail
      : `The chat request failed (${response.status}). Please try again.`;
    throw new ChatApiError(message, response.status);
  }

  return response.json();
}

function sessionStorageKey(courseId) {
  return `${SESSION_STORAGE_PREFIX}${courseId}`;
}

export function getSavedChatSessionId(courseId) {
  return sessionStorage.getItem(sessionStorageKey(courseId));
}

export function saveChatSessionId(courseId, sessionId) {
  sessionStorage.setItem(sessionStorageKey(courseId), sessionId);
}

export function clearSavedChatSessionId(courseId) {
  sessionStorage.removeItem(sessionStorageKey(courseId));
}

export function createChatSession(courseId) {
  return request(`${CHAT_API}/sessions`, {
    method: 'POST',
    body: JSON.stringify({ course_id: courseId }),
  });
}

export function listChatSessions(courseId) {
  const query = new URLSearchParams();
  if (courseId) query.set('course_id', courseId);
  const suffix = query.size ? `?${query}` : '';
  return request(`${CHAT_API}/sessions${suffix}`);
}

export function getChatHistory(courseId, sessionId, { pageSize = 25, beforeMessageId } = {}) {
  const query = new URLSearchParams({ page_size: String(pageSize) });
  if (beforeMessageId) query.set('before_message_id', beforeMessageId);
  return request(
    `${CHAT_API}/courses/${encodeURIComponent(courseId)}/sessions/${encodeURIComponent(sessionId)}/history?${query}`,
  );
}

export function sendChatMessage(courseId, sessionId, question) {
  return request(
    `${CHAT_API}/courses/${encodeURIComponent(courseId)}/sessions/${encodeURIComponent(sessionId)}/messages`,
    { method: 'POST', body: JSON.stringify({ question }) },
  );
}
