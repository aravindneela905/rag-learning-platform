import { useEffect, useState } from 'react';
import AuthPage from './components/AuthPage.jsx';
import Dashboard from './components/Dashboard.jsx';
import {
  clearAccessToken,
  getAccessToken,
  getCurrentUser,
  login,
  register,
} from './services/auth.js';
import './App.css';

export default function App() {
  const [user, setUser] = useState(null);
  const [isCheckingSession, setIsCheckingSession] = useState(true);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [mode, setMode] = useState('login');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let isActive = true;
    const token = getAccessToken();

    if (!token) {
      setIsCheckingSession(false);
      return () => {
        isActive = false;
      };
    }

    getCurrentUser(token)
      .then((currentUser) => {
        if (isActive) setUser(currentUser);
      })
      .catch((sessionError) => {
        if (!isActive) return;
        if (sessionError.status === 401) clearAccessToken();
        setError(
          sessionError.status === 401
            ? 'Your session has expired. Please sign in again.'
            : 'We could not verify your session. Please sign in again.',
        );
      })
      .finally(() => {
        if (isActive) setIsCheckingSession(false);
      });

    return () => {
      isActive = false;
    };
  }, []);

  async function handleLogin({ email, password }) {
    setIsSubmitting(true);
    setError('');
    setMessage('');

    try {
      const token = await login(email, password);
      const currentUser = await getCurrentUser(token);
      if (!['student', 'teacher'].includes(currentUser.role)) {
        throw new Error('This account has an unsupported role. Please contact support.');
      }
      setUser(currentUser);
    } catch (loginError) {
      clearAccessToken();
      setError(
        loginError.status === 401
          ? 'That email and password combination was not recognized.'
          : loginError.message || 'Sign in failed. Please try again.',
      );
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleRegister({ fullName, email, password }) {
    setIsSubmitting(true);
    setError('');
    setMessage('');

    try {
      await register({ fullName, email, password });
      setMode('login');
      setMessage('Your student account is ready. Sign in to continue.');
    } catch (registrationError) {
      setError(registrationError.message || 'Registration failed. Please try again.');
    } finally {
      setIsSubmitting(false);
    }
  }

  function handleLogout() {
    clearAccessToken();
    setUser(null);
    setError('');
    setMessage('You have been signed out.');
    setMode('login');
  }

  if (isCheckingSession) {
    return (
      <main className="screen-center" aria-live="polite">
        <div className="loading-indicator" />
        <p>Checking your session…</p>
      </main>
    );
  }

  if (user) return <Dashboard user={user} onLogout={handleLogout} />;

  return (
    <AuthPage
      mode={mode}
      onModeChange={(nextMode) => {
        setMode(nextMode);
        setError('');
        setMessage('');
      }}
      onLogin={handleLogin}
      onRegister={handleRegister}
      isSubmitting={isSubmitting}
      error={error}
      message={message}
    />
  );
}
