const AUTH_API = '/api/v1/auth';
const TOKEN_STORAGE_KEY = 'rag_learning_platform_access_token';

class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

async function getErrorMessage(response) {
  const body = await response.json().catch(() => null);
  const detail = body?.detail;

  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail.map((item) => item.msg).filter(Boolean).join(' ');
  }
  return `The request failed (${response.status}). Please try again.`;
}

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new ApiError('Could not reach the server. Check that the backend is running.');
  }

  if (!response.ok) {
    throw new ApiError(await getErrorMessage(response), response.status);
  }
  return response.json();
}

export function getAccessToken() {
  return sessionStorage.getItem(TOKEN_STORAGE_KEY);
}

export function clearAccessToken() {
  sessionStorage.removeItem(TOKEN_STORAGE_KEY);
}

export async function register({ fullName, email, password }) {
  return request(`${AUTH_API}/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      full_name: fullName.trim(),
      email: email.trim().toLowerCase(),
      password,
    }),
  });
}

export async function login(email, password) {
  const form = new URLSearchParams();
  form.set('username', email.trim().toLowerCase());
  form.set('password', password);

  const tokenResponse = await request(`${AUTH_API}/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: form,
  });

  if (!tokenResponse.access_token) {
    throw new ApiError('The server did not return an access token. Please try again.');
  }

  sessionStorage.setItem(TOKEN_STORAGE_KEY, tokenResponse.access_token);
  return tokenResponse.access_token;
}

export function getCurrentUser(token = getAccessToken()) {
  if (!token) {
    return Promise.reject(new ApiError('Please sign in to continue.', 401));
  }

  return request(`${AUTH_API}/me`, {
    headers: { Authorization: `Bearer ${token}` },
  });
}
