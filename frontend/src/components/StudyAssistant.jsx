import { useEffect, useRef, useState } from 'react';
import {
  clearSavedChatSessionId,
  createChatSession,
  getChatHistory,
  getSavedChatSessionId,
  listChatSessions,
  saveChatSessionId,
  sendChatMessage,
} from '../services/chat.js';

function formatChatError(error) {
  if (error.status === 401) return 'Your session has expired. Please sign in again.';
  if (error.status === 403) return 'You do not have access to this course.';
  if (error.status === 404) return 'This chat session or course could not be found.';
  if (error.status === 503) return 'The study assistant is temporarily unavailable. Please try again.';
  return error.message || 'Something went wrong. Please try again.';
}

function renderAnswer(text) {
  return text.split(/(\[S\d+\])/g).map((part, index) => (
    /^\[S\d+\]$/.test(part)
      ? <span className="citation-marker" key={`${part}-${index}`}>{part}</span>
      : part
  ));
}

function citationsForMessage(message) {
  return Array.isArray(message.citations) ? message.citations : [];
}

export default function StudyAssistant({ course, onClose, onLogout }) {
  const [sessionId, setSessionId] = useState(null);
  const [chatSessions, setChatSessions] = useState([]);
  const [messages, setMessages] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isSending, setIsSending] = useState(false);
  const [isLoadingOlder, setIsLoadingOlder] = useState(false);
  const [hasOlder, setHasOlder] = useState(false);
  const [nextCursor, setNextCursor] = useState(null);
  const [question, setQuestion] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const messageListRef = useRef(null);
  const preserveMessagePositionRef = useRef(false);

  useEffect(() => {
    let isActive = true;

    async function openSession() {
      setIsLoading(true);
      setError('');
      setNotice('');
      try {
        const availableSessions = await listChatSessions(course.id);
        if (!isActive) return;
        setChatSessions(availableSessions);
        const savedSessionId = getSavedChatSessionId(course.id);
        const selectedSession = availableSessions.find((item) => item.id === savedSessionId)
          || availableSessions[0];
        if (!selectedSession) {
          clearSavedChatSessionId(course.id);
          setSessionId(null);
          setMessages([]);
          setHasOlder(false);
          setNextCursor(null);
          return;
        }

        const history = await getChatHistory(course.id, selectedSession.id);
        if (!isActive) return;
        saveChatSessionId(course.id, selectedSession.id);
        setSessionId(selectedSession.id);
        setMessages(history.messages);
        setHasOlder(history.has_older);
        setNextCursor(history.next_cursor);
      } catch (loadError) {
        if (!isActive) return;
        if (loadError.status === 401) onLogout();
        else if (loadError.status === 404) {
          clearSavedChatSessionId(course.id);
          setSessionId(null);
          setMessages([]);
          setError('That conversation is no longer available. Select another conversation or start a new one.');
        } else setError(formatChatError(loadError));
      } finally {
        if (isActive) setIsLoading(false);
      }
    }

    openSession();
    return () => { isActive = false; };
  }, [course.id, onLogout]);

  async function handleSelectSession(selectedId) {
    if (isLoading || selectedId === sessionId) return;
    setIsLoading(true);
    setError('');
    setNotice('');
    try {
      const history = await getChatHistory(course.id, selectedId);
      setSessionId(selectedId);
      saveChatSessionId(course.id, selectedId);
      setMessages(history.messages);
      setHasOlder(history.has_older);
      setNextCursor(history.next_cursor);
    } catch (historyError) {
      if (historyError.status === 401) onLogout();
      else if (historyError.status === 404) {
        if (getSavedChatSessionId(course.id) === selectedId) clearSavedChatSessionId(course.id);
        setSessionId(null);
        setMessages([]);
        setHasOlder(false);
        setNextCursor(null);
        setError('That conversation is no longer available. Select another conversation or start a new one.');
      } else setError(formatChatError(historyError));
    } finally {
      setIsLoading(false);
    }
  }

  useEffect(() => {
    if (preserveMessagePositionRef.current) {
      preserveMessagePositionRef.current = false;
      return;
    }
    const container = messageListRef.current;
    if (container) container.scrollTop = container.scrollHeight;
  }, [messages]);

  async function handleLoadOlder() {
    if (!sessionId || !nextCursor || isLoadingOlder) return;
    setIsLoadingOlder(true);
    setError('');
    try {
      const history = await getChatHistory(course.id, sessionId, { beforeMessageId: nextCursor });
      preserveMessagePositionRef.current = true;
      setMessages((current) => [...history.messages, ...current]);
      setHasOlder(history.has_older);
      setNextCursor(history.next_cursor);
    } catch (historyError) {
      if (historyError.status === 401) onLogout();
      else if (historyError.status === 404) {
        if (getSavedChatSessionId(course.id) === sessionId) clearSavedChatSessionId(course.id);
        setSessionId(null);
        setMessages([]);
        setError('That conversation is no longer available. Select another conversation or start a new one.');
      } else setError(formatChatError(historyError));
    } finally {
      setIsLoadingOlder(false);
    }
  }

  async function handleStartNewSession() {
    setIsLoading(true);
    setError('');
    try {
      const newSession = await createChatSession(course.id);
      saveChatSessionId(course.id, newSession.id);
      setChatSessions((current) => [
        { ...newSession, last_updated_at: newSession.created_at },
        ...current.filter((item) => item.id !== newSession.id),
      ]);
      setSessionId(newSession.id);
      setMessages([]);
      setHasOlder(false);
      setNextCursor(null);
      setNotice('A new conversation is ready.');
    } catch (sessionError) {
      if (sessionError.status === 401) onLogout();
      else setError(formatChatError(sessionError));
    } finally {
      setIsLoading(false);
    }
  }

  async function handleSubmit(event) {
    event.preventDefault();
    const trimmedQuestion = question.trim();
    if (!trimmedQuestion || isSending) return;

    setIsSending(true);
    setError('');
    setNotice('');
    let activeSessionId = sessionId;
    try {
      if (!activeSessionId) {
        const newSession = await createChatSession(course.id);
        activeSessionId = newSession.id;
        setSessionId(activeSessionId);
        saveChatSessionId(course.id, activeSessionId);
        setChatSessions((current) => [
          { ...newSession, last_updated_at: newSession.created_at },
          ...current.filter((item) => item.id !== newSession.id),
        ]);
      }
      const response = await sendChatMessage(course.id, activeSessionId, trimmedQuestion);
      setChatSessions((current) => current
        .map((item) => (
          item.id === activeSessionId ? { ...item, last_updated_at: response.created_at } : item
        ))
        .sort((left, right) => new Date(right.last_updated_at) - new Date(left.last_updated_at)));
      setMessages((current) => [
        ...current,
        {
          id: response.user_message_id,
          role: 'user',
          content: trimmedQuestion,
          citations: null,
        },
        {
          id: response.assistant_message_id,
          role: 'assistant',
          content: response.answer,
          citations: response.citations,
          created_at: response.created_at,
        },
      ]);
      setQuestion('');
    } catch (sendError) {
      if (sendError.status === 401) onLogout();
      else if (sendError.status === 404) {
        if (getSavedChatSessionId(course.id) === activeSessionId) clearSavedChatSessionId(course.id);
        setSessionId(null);
        setMessages([]);
        setError('That conversation is no longer available. Select another conversation or start a new one.');
      } else setError(formatChatError(sendError));
    } finally {
      setIsSending(false);
    }
  }

  return (
    <section className="study-assistant" aria-labelledby="study-assistant-title">
      <header className="study-assistant-header">
        <div className="study-assistant-heading">
          <button className="assistant-back-button" type="button" onClick={onClose}>Back to courses</button>
          <span className="card-label">AI STUDY ASSISTANT</span>
          <h2 id="study-assistant-title">{course.title}</h2>
          <p>Ask a question about the materials in this course.</p>
        </div>
        <div className="assistant-header-actions">
          <button type="button" className="assistant-new-chat-button" onClick={handleStartNewSession} disabled={isLoading}>
            New Conversation
          </button>
          <span className="assistant-status"><span /> Course chat</span>
        </div>
      </header>

      <section className="assistant-history" aria-labelledby="assistant-history-title">
        <div className="assistant-history-heading">
          <h3 id="assistant-history-title">Chat History</h3>
          <span>{chatSessions.length} {chatSessions.length === 1 ? 'conversation' : 'conversations'}</span>
        </div>
        {chatSessions.length === 0 ? (
          <p className="assistant-history-empty">No previous conversations. Start one with the button above or send your first question.</p>
        ) : (
          <div className="assistant-history-list">
            {chatSessions.map((item) => (
              <button
                type="button"
                className={`assistant-history-item${sessionId === item.id ? ' assistant-history-item-active' : ''}`}
                key={item.id}
                onClick={() => handleSelectSession(item.id)}
                disabled={isLoading}
                aria-pressed={sessionId === item.id}
              >
                <span>Conversation</span>
                <time dateTime={item.last_updated_at}>
                  Updated {new Date(item.last_updated_at).toLocaleString()}
                </time>
              </button>
            ))}
          </div>
        )}
      </section>

      {notice && <p className="assistant-notice" role="status">{notice}</p>}
      {error && <div className="assistant-error" role="alert">
        <p>{error}</p>
        {error.includes('start a new one') && (
          <button type="button" className="assistant-retry-button" onClick={handleStartNewSession}>
            Start new conversation
          </button>
        )}
      </div>}

      <div className="assistant-message-list" ref={messageListRef} aria-live="polite" aria-relevant="additions">
        {isLoading ? (
          <p className="assistant-state" role="status">Opening your conversation...</p>
        ) : messages.length === 0 ? (
          <div className="assistant-empty-state">
            <span className="assistant-empty-icon" aria-hidden="true">?</span>
            <h3>What would you like to understand?</h3>
            <p>Ask about the course notes and the assistant will answer with source citations when available.</p>
          </div>
        ) : (
          <>
            {hasOlder && (
              <button
                type="button"
                className="assistant-load-older"
                onClick={handleLoadOlder}
                disabled={isLoadingOlder}
              >
                {isLoadingOlder ? 'Loading older messages...' : 'Load older messages'}
              </button>
            )}
            {messages.map((message) => (
              <article className={`assistant-message assistant-message-${message.role}`} key={message.id}>
                <span className="assistant-message-role">{message.role === 'user' ? 'You' : 'Study Assistant'}</span>
                <p className="assistant-message-content">{renderAnswer(message.content)}</p>
                {message.role === 'assistant' && citationsForMessage(message).length > 0 && (
                  <div className="assistant-citations" aria-label="Sources">
                    {citationsForMessage(message).map((citation) => (
                      <div className="assistant-citation" key={citation.source_id}>
                        <span className="citation-marker">[{citation.source_id}]</span>
                        <span>{citation.original_filename}</span>
                        <span>Page{citation.page_start === citation.page_end ? '' : 's'} {citation.page_start}{citation.page_end === citation.page_start ? '' : `-${citation.page_end}`}</span>
                      </div>
                    ))}
                  </div>
                )}
              </article>
            ))}
          </>
        )}
        {isSending && <p className="assistant-thinking" role="status">Preparing an answer from your course notes...</p>}
      </div>

      <form className="assistant-composer" onSubmit={handleSubmit}>
        <label className="visually-hidden" htmlFor="assistant-question">Your question</label>
        <textarea
          id="assistant-question"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          placeholder="Ask a question about this course..."
          rows={2}
          maxLength={5000}
          disabled={isLoading || isSending}
        />
        <button type="submit" className="assistant-send-button" disabled={isLoading || isSending || !question.trim()}>
          {isSending ? 'Sending...' : 'Send'}
        </button>
        <span className="assistant-input-hint">Answers are based on available course notes.</span>
      </form>
    </section>
  );
}
