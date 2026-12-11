import { getAccessToken } from './auth.js';

const DOCUMENTS_API = '/api/v1';

export class DocumentApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = 'DocumentApiError';
    this.status = status;
  }
}

async function request(path, options = {}) {
  const token = getAccessToken();
  if (!token) {
    throw new DocumentApiError('Your session has expired. Please sign in again.', 401);
  }

  let response;
  try {
    response = await fetch(path, {
      ...options,
      headers: {
        ...options.headers,
        Authorization: `Bearer ${token}`,
      },
    });
  } catch {
    throw new DocumentApiError('Could not reach the server. Check that the backend is running.');
  }

  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const message = typeof body?.detail === 'string'
      ? body.detail
      : `The document request failed (${response.status}). Please try again.`;
    throw new DocumentApiError(message, response.status);
  }

  if (response.status === 204) return null;
  return response.json();
}

export function listCourseDocuments(courseId) {
  return request(`${DOCUMENTS_API}/courses/${encodeURIComponent(courseId)}/documents`);
}

export function uploadCourseDocument(courseId, file) {
  const form = new FormData();
  form.append('file', file);
  return request(`${DOCUMENTS_API}/courses/${encodeURIComponent(courseId)}/documents`, {
    method: 'POST',
    body: form,
  });
}

export function deleteCourseDocument(courseId, documentId) {
  return request(
    `${DOCUMENTS_API}/courses/${encodeURIComponent(courseId)}/documents/${encodeURIComponent(documentId)}`,
    { method: 'DELETE' },
  );
}
