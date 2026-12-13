import { getAccessToken } from './auth.js';

const COURSES_API = '/api/v1/courses';

export class CourseApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = 'CourseApiError';
    this.status = status;
  }
}

async function request(path, options = {}) {
  const token = getAccessToken();
  if (!token) {
    throw new CourseApiError('Your session has expired. Please sign in again.', 401);
  }

  let response;
  try {
    response = await fetch(path, {
      ...options,
      headers: { ...options.headers, Authorization: `Bearer ${token}` },
    });
  } catch {
    throw new CourseApiError('Could not reach the server. Check that the backend is running.');
  }

  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const message = typeof body?.detail === 'string'
      ? body.detail
      : `The course request failed (${response.status}). Please try again.`;
    throw new CourseApiError(message, response.status);
  }

  if (response.status === 204) return null;
  return response.json();
}

export function listAvailableCourses() {
  return request(`${COURSES_API}/available`);
}

export function listMyCourses() {
  return request(`${COURSES_API}/mine`);
}

export function getCourseAnalytics(courseId, { quizId, studentId } = {}) {
  const params = new URLSearchParams();
  if (quizId) params.set('quiz_id', quizId);
  if (studentId) params.set('student_id', studentId);
  const query = params.toString();
  return request(`${COURSES_API}/${encodeURIComponent(courseId)}/analytics${query ? `?${query}` : ''}`);
}

export function createCourse({ title, description }) {
  return request(COURSES_API, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title, description }),
  });
}

export function updateCourse(courseId, { title, description }) {
  return request(`${COURSES_API}/${encodeURIComponent(courseId)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title, description }),
  });
}

export function archiveCourse(courseId) {
  return request(`${COURSES_API}/${encodeURIComponent(courseId)}/archive`, { method: 'POST' });
}

export function restoreCourse(courseId) {
  return request(`${COURSES_API}/${encodeURIComponent(courseId)}/restore`, { method: 'POST' });
}

export function deleteCourse(courseId) {
  return request(`${COURSES_API}/${encodeURIComponent(courseId)}`, { method: 'DELETE' });
}

export function enrollInCourse(courseId) {
  return request(`${COURSES_API}/${encodeURIComponent(courseId)}/enroll`, { method: 'POST' });
}

export function removeStudentFromCourse(courseId, studentId) {
  return request(
    `${COURSES_API}/${encodeURIComponent(courseId)}/enrollments/${encodeURIComponent(studentId)}`,
    { method: 'DELETE' },
  );
}
