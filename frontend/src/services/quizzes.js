import { getAccessToken } from './auth.js';

const QUIZZES_API = '/api/v1';

export class QuizApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = 'QuizApiError';
    this.status = status;
  }
}

async function request(path, options = {}) {
  const token = getAccessToken();
  if (!token) {
    throw new QuizApiError('Your session has expired. Please sign in again.', 401);
  }

  let response;
  try {
    response = await fetch(path, {
      ...options,
      headers: {
        ...(options.body ? { 'Content-Type': 'application/json' } : {}),
        ...options.headers,
        Authorization: `Bearer ${token}`,
      },
    });
  } catch {
    throw new QuizApiError('Could not reach the server. Check that the backend is running.');
  }

  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const message = typeof body?.detail === 'string'
      ? body.detail
      : `The quiz request failed (${response.status}). Please try again.`;
    throw new QuizApiError(message, response.status);
  }

  return response.json();
}

export function listCourseQuizzes(courseId) {
  return request(`${QUIZZES_API}/courses/${encodeURIComponent(courseId)}/quizzes`);
}

export function generateCourseQuiz(
  courseId,
  { title, question_count: questionCount, mode = 'all', document_ids: documentIds },
) {
  const body = { title, question_count: questionCount, mode };
  if (mode !== 'all') body.document_ids = documentIds;
  return request(`${QUIZZES_API}/courses/${encodeURIComponent(courseId)}/quizzes/generate`, {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function getQuiz(quizId) {
  return request(`${QUIZZES_API}/quizzes/${encodeURIComponent(quizId)}`);
}

export function publishQuiz(quizId) {
  return request(`${QUIZZES_API}/quizzes/${encodeURIComponent(quizId)}/publish`, {
    method: 'POST',
  });
}

export function submitQuizAttempt(quizId, answers) {
  return request(`${QUIZZES_API}/quizzes/${encodeURIComponent(quizId)}/attempts`, {
    method: 'POST',
    body: JSON.stringify({ answers }),
  });
}

export function getQuizAttempt(quizId, attemptId) {
  return request(
    `${QUIZZES_API}/quizzes/${encodeURIComponent(quizId)}/attempts/${encodeURIComponent(attemptId)}`,
  );
}

export function listQuizAttempts({ quizId, courseId } = {}) {
  const params = new URLSearchParams();
  if (quizId) params.set('quiz_id', quizId);
  if (courseId) params.set('course_id', courseId);
  const query = params.toString();
  return request(`${QUIZZES_API}/quiz-attempts${query ? `?${query}` : ''}`);
}
