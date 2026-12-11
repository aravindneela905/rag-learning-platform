import { useState } from 'react';

export default function AuthPage({
  mode,
  onModeChange,
  onLogin,
  onRegister,
  isSubmitting,
  error,
  message,
}) {
  const isRegistering = mode === 'register';
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [formError, setFormError] = useState('');

  async function handleSubmit(event) {
    event.preventDefault();
    setFormError('');

    if (isRegistering && password !== confirmation) {
      setFormError('The passwords do not match.');
      return;
    }
    if (isRegistering && (fullName.trim().length < 2 || fullName.trim().length > 200)) {
      setFormError('Use a full name between 2 and 200 characters.');
      return;
    }
    if (isRegistering && (password.length < 8 || password.length > 128)) {
      setFormError('Use a password between 8 and 128 characters.');
      return;
    }

    const credentials = { fullName: fullName.trim(), email, password };
    if (isRegistering) await onRegister(credentials);
    else await onLogin(credentials);
  }

  function changeMode(nextMode) {
    setFormError('');
    setPassword('');
    setConfirmation('');
    onModeChange(nextMode);
  }

  return (
    <main className="auth-layout">
      <section className="welcome-panel" aria-label="About the learning platform">
        <a className="brand" href="/" aria-label="RAG Learning Platform home">
          <span className="brand-mark" aria-hidden="true">R</span>
          <span>Learnwell</span>
        </a>

        <div className="welcome-copy">
          <span className="eyebrow">YOUR LEARNING SPACE</span>
          <h1>Good learning starts with the right questions.</h1>
          <p>
            Bring your course materials together and make room for clearer,
            more confident learning.
          </p>
          <div className="welcome-note">
            <span className="note-icon" aria-hidden="true">✦</span>
            <span>Sign in to pick up where your learning takes you.</span>
          </div>
        </div>

        <div className="welcome-footer">A focused space for teaching and learning</div>
        <div className="welcome-orb welcome-orb-one" aria-hidden="true" />
        <div className="welcome-orb welcome-orb-two" aria-hidden="true" />
      </section>

      <section className="form-panel">
        <div className="auth-card">
          <div className="mobile-brand brand">
            <span className="brand-mark" aria-hidden="true">R</span>
            <span>Learnwell</span>
          </div>

          <div className="form-heading">
            <span className="eyebrow">{isRegistering ? 'GET STARTED' : 'WELCOME BACK'}</span>
            <h2>{isRegistering ? 'Create your account' : 'Sign in to your account'}</h2>
            <p>
              {isRegistering
                ? 'Create a student account to get started.'
                : 'Enter your details to continue to your learning space.'}
            </p>
          </div>

          {(formError || error || message) && (
            <div
              className={`form-alert ${formError || error ? 'form-alert-error' : 'form-alert-success'}`}
              role={formError || error ? 'alert' : 'status'}
              aria-live="polite"
            >
              {formError || error || message}
            </div>
          )}

          <form className="auth-form" onSubmit={handleSubmit}>
            {isRegistering && (
              <>
                <label htmlFor="full-name">Full name</label>
                <input
                  id="full-name"
                  name="full_name"
                  type="text"
                  autoComplete="name"
                  value={fullName}
                  onChange={(event) => setFullName(event.target.value)}
                  minLength={2}
                  maxLength={200}
                  required
                />
              </>
            )}
            <label htmlFor="email">Email address</label>
            <input
              id="email"
              name="email"
              type="email"
              autoComplete="email"
              placeholder="you@example.com"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              required
            />

            <div className="password-label-row">
              <label htmlFor="password">Password</label>
              {!isRegistering && <span className="field-hint">8–128 characters</span>}
            </div>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete={isRegistering ? 'new-password' : 'current-password'}
              placeholder="Enter your password"
              minLength={isRegistering ? 8 : undefined}
              maxLength={128}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />

            {isRegistering && (
              <>
                <label htmlFor="confirmation">Confirm password</label>
                <input
                  id="confirmation"
                  name="confirmation"
                  type="password"
                  autoComplete="new-password"
                  placeholder="Enter your password again"
                  minLength={8}
                  maxLength={128}
                  value={confirmation}
                  onChange={(event) => setConfirmation(event.target.value)}
                  required
                />
                <p className="registration-note">Registration creates a student account.</p>
              </>
            )}

            <button className="primary-button" type="submit" disabled={isSubmitting}>
              {isSubmitting
                ? isRegistering ? 'Creating account…' : 'Signing in…'
                : isRegistering ? 'Create account' : 'Sign in'}
              {!isSubmitting && <span aria-hidden="true">→</span>}
            </button>
          </form>

          <p className="mode-switch">
            {isRegistering ? 'Already have an account?' : 'New to Learnwell?'}{' '}
            <button
              type="button"
              className="text-button"
              onClick={() => changeMode(isRegistering ? 'login' : 'register')}
              disabled={isSubmitting}
            >
              {isRegistering ? 'Sign in' : 'Create a student account'}
            </button>
          </p>

          <p className="form-footnote">Your account keeps your learning space personal and secure.</p>
        </div>
      </section>
    </main>
  );
}
