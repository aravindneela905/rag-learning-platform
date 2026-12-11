import { useEffect, useState } from 'react';
import { listCourseDocuments } from '../services/documents.js';
import { generateCourseQuiz, getQuiz, listCourseQuizzes, publishQuiz } from '../services/quizzes.js';

function quizErrorMessage(error) {
  if (error.status === 401) return 'Your session has expired. Please sign in again.';
  if (error.status === 403) return 'You do not have permission to manage quizzes for this course.';
  if (error.status === 404) return 'This quiz or course could not be found.';
  return error.message || 'Something went wrong. Please try again.';
}

function QuizStatus({ status }) {
  return <span className={`quiz-status quiz-status-${status}`}>{status}</span>;
}

function isPublishableQuiz(quiz) {
  if (!Array.isArray(quiz.questions) || quiz.questions.length === 0) return false;
  return quiz.questions.every((question) => {
    if (!question.question_text?.trim() || !question.explanation?.trim()) return false;
    if (!Array.isArray(question.options) || question.options.length !== 4) return false;
    const ids = question.options.map((option) => option.id);
    const texts = question.options.map((option) => option.text?.trim().toLocaleLowerCase());
    return ids.join(',') === 'A,B,C,D'
      && new Set(texts).size === 4
      && texts.every(Boolean)
      && ids.includes(question.correct_option_id)
      && Array.isArray(question.source_chunk_ids)
      && question.source_chunk_ids.length > 0
      && new Set(question.source_chunk_ids).size === question.source_chunk_ids.length;
  });
}

export default function QuizManagement({ course, documentRefreshVersion = 0, onLogout }) {
  const [quizzes, setQuizzes] = useState([]);
  const [readyDocuments, setReadyDocuments] = useState([]);
  const [selectedDocumentIds, setSelectedDocumentIds] = useState([]);
  const [selectedQuiz, setSelectedQuiz] = useState(null);
  const [title, setTitle] = useState('');
  const [questionCount, setQuestionCount] = useState('5');
  const [isLoading, setIsLoading] = useState(true);
  const [isLoadingDocuments, setIsLoadingDocuments] = useState(true);
  const [documentLoadAttempt, setDocumentLoadAttempt] = useState(0);
  const [loadingQuizId, setLoadingQuizId] = useState(null);
  const [isGenerating, setIsGenerating] = useState(false);
  const [publishingQuizId, setPublishingQuizId] = useState(null);
  const [listError, setListError] = useState('');
  const [documentError, setDocumentError] = useState('');
  const [formError, setFormError] = useState('');
  const [reviewError, setReviewError] = useState('');
  const [successMessage, setSuccessMessage] = useState('');

  async function refreshQuizzes(showLoading = false) {
    if (showLoading) setIsLoading(true);
    setListError('');
    try {
      setQuizzes(await listCourseQuizzes(course.id));
    } catch (error) {
      if (error.status === 401) onLogout();
      else setListError(quizErrorMessage(error));
    } finally {
      if (showLoading) setIsLoading(false);
    }
  }

  useEffect(() => {
    refreshQuizzes(true);
  }, [course.id]);

  useEffect(() => {
    let isCurrentCourse = true;
    setDocumentError('');
    setIsLoadingDocuments(true);

    listCourseDocuments(course.id)
      .then((documents) => {
        if (isCurrentCourse) {
          const seenIds = new Set();
          const ready = documents.filter((document) => {
            if (
              document.course_id !== course.id
              || document.status !== 'ready'
              || seenIds.has(document.id)
            ) return false;
            seenIds.add(document.id);
            return true;
          });
          setReadyDocuments(ready);
          const availableIds = new Set(ready.map((document) => document.id));
          setSelectedDocumentIds((selectedIds) => selectedIds.filter((id) => availableIds.has(id)));
        }
      })
      .catch((error) => {
        if (!isCurrentCourse) return;
        if (error.status === 401) onLogout();
        else setDocumentError(quizErrorMessage(error));
      })
      .finally(() => {
        if (isCurrentCourse) setIsLoadingDocuments(false);
      });

    return () => {
      isCurrentCourse = false;
    };
  }, [course.id, documentLoadAttempt, documentRefreshVersion]);

  function toggleDocumentSelection(documentId) {
    setSelectedDocumentIds((currentIds) => {
      return currentIds.includes(documentId)
        ? currentIds.filter((id) => id !== documentId)
        : [...currentIds, documentId];
    });
    setFormError('');
  }

  async function handleGenerate(event) {
    event.preventDefault();
    if (!title.trim() || isGenerating) return;

    if (isLoadingDocuments || documentError) {
      setFormError('Wait for the course PDFs to finish loading before generating a quiz.');
      return;
    }
    if (readyDocuments.length === 0) {
      setFormError('This course has no ready PDFs to use for quiz generation.');
      return;
    }

    const selectedReadyIds = readyDocuments
      .filter((document) => selectedDocumentIds.includes(document.id))
      .map((document) => document.id);
    if (selectedReadyIds.length === 0) {
      setFormError('Select at least one ready PDF for this quiz.');
      return;
    }

    setIsGenerating(true);
    setFormError('');
    setReviewError('');
    setSuccessMessage('');
    try {
      const generated = await generateCourseQuiz(course.id, {
        title: title.trim(),
        question_count: Number(questionCount),
        mode: 'selected',
        document_ids: selectedReadyIds,
      });
      setTitle('');
      setSelectedQuiz(generated);
      setSuccessMessage(`Generated “${generated.title}” as a draft. Review the questions before publishing.`);
      await refreshQuizzes();
    } catch (error) {
      if (error.status === 401) onLogout();
      else setFormError(quizErrorMessage(error));
    } finally {
      setIsGenerating(false);
    }
  }

  async function handleOpenQuiz(quizId) {
    setLoadingQuizId(quizId);
    setReviewError('');
    setSuccessMessage('');
    try {
      setSelectedQuiz(await getQuiz(quizId));
    } catch (error) {
      if (error.status === 401) onLogout();
      else setReviewError(quizErrorMessage(error));
    } finally {
      setLoadingQuizId(null);
    }
  }

  async function handlePublish(quizId) {
    setPublishingQuizId(quizId);
    setReviewError('');
    setSuccessMessage('');
    try {
      const published = await publishQuiz(quizId);
      setSelectedQuiz(published);
      setSuccessMessage('Quiz published. Enrolled students can now view and attempt it.');
      await refreshQuizzes();
    } catch (error) {
      if (error.status === 401) onLogout();
      else setReviewError(quizErrorMessage(error));
    } finally {
      setPublishingQuizId(null);
    }
  }

  return (
    <section className="course-section teacher-quiz-section" aria-labelledby="quiz-management-heading">
      <div className="course-section-heading">
        <div>
          <span className="card-label">ASSESS LEARNING</span>
          <h3 id="quiz-management-heading">Quiz Management</h3>
        </div>
        <span className="course-count">{quizzes.length}</span>
      </div>

      {successMessage && <p className="course-message" role="status">{successMessage}</p>}
      {formError && <p className="course-form-error" role="alert">{formError}</p>}

      <div className="quiz-management-grid">
        <div className="quiz-list-panel">
          <h4>Course quizzes</h4>
          {isLoading ? (
            <p className="course-state" role="status">Loading quizzes...</p>
          ) : listError ? (
            <div className="course-state course-state-error" role="alert">
              <p>{listError}</p>
              <button className="course-retry-button" type="button" onClick={() => refreshQuizzes(true)}>Try again</button>
            </div>
          ) : quizzes.length === 0 ? (
            <p className="course-state">No quizzes yet. Generate one from this course’s PDF materials.</p>
          ) : (
            <div className="quiz-list">
              {quizzes.map((quiz) => (
                <article className="quiz-list-item" key={quiz.id}>
                  <div className="quiz-list-copy">
                    <h5>{quiz.title}</h5>
                    <span>{quiz.question_count} {quiz.question_count === 1 ? 'question' : 'questions'}</span>
                  </div>
                  <QuizStatus status={quiz.status} />
                  <button
                    className="quiz-review-button"
                    type="button"
                    onClick={() => handleOpenQuiz(quiz.id)}
                    disabled={loadingQuizId === quiz.id}
                  >
                    {loadingQuizId === quiz.id ? 'Loading...' : 'Review'}
                  </button>
                </article>
              ))}
            </div>
          )}
        </div>

        <div className="quiz-generate-panel">
          <h4>Generate a quiz</h4>
          <p>Select one or more ready PDFs to use as quiz sources.</p>
          <form className="teacher-course-form" onSubmit={handleGenerate}>
            <div className="quiz-source-heading">
              <strong>Ready PDFs</strong>
              <span>{readyDocuments.length} available · {selectedDocumentIds.length} selected</span>
            </div>
            {isLoadingDocuments ? (
              <p className="course-state" role="status">Loading course PDFs...</p>
            ) : documentError ? (
              <div className="course-state course-state-error" role="alert">
                <p>{documentError}</p>
                <button
                  className="course-retry-button"
                  type="button"
                  onClick={() => setDocumentLoadAttempt((attempt) => attempt + 1)}
                >
                  Try again
                </button>
              </div>
            ) : readyDocuments.length === 0 ? (
              <p className="course-state">No ready PDFs are available in this course.</p>
            ) : (
              <ul className="quiz-document-list">
                {readyDocuments.map((document) => {
                  const isSelected = selectedDocumentIds.includes(document.id);
                  return (
                    <li key={document.id}>
                      <span className="quiz-document-name">
                        {document.original_name}
                        <small className="quiz-document-status">Status: Ready</small>
                      </span>
                      <button
                        className={`quiz-document-toggle${isSelected ? ' is-selected' : ''}`}
                        type="button"
                        aria-pressed={isSelected}
                        onClick={() => toggleDocumentSelection(document.id)}
                        disabled={isGenerating}
                      >
                        {isSelected ? 'Selected' : 'Select'}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}

            <label htmlFor="quiz-title">Quiz title</label>
            <input
              id="quiz-title"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              maxLength={200}
              required
              placeholder="e.g. Cell Biology Review"
              disabled={isGenerating}
            />
            <label htmlFor="quiz-question-count">Number of questions</label>
            <select
              id="quiz-question-count"
              value={questionCount}
              onChange={(event) => setQuestionCount(event.target.value)}
              disabled={isGenerating}
            >
              {Array.from({ length: 20 }, (_, index) => index + 1).map((count) => (
                <option key={count} value={count}>{count}</option>
              ))}
            </select>
            <button
              className="primary-button teacher-create-button"
              type="submit"
              disabled={isGenerating || isLoadingDocuments || Boolean(documentError) || readyDocuments.length === 0 || selectedDocumentIds.length === 0 || !title.trim()}
            >
              {isGenerating ? 'Generating quiz...' : 'Generate Quiz'}
            </button>
          </form>
        </div>
      </div>

      {reviewError && <p className="course-form-error quiz-review-error" role="alert">{reviewError}</p>}
      {selectedQuiz && (
        <section className="quiz-review" aria-labelledby="quiz-review-heading">
          <div className="quiz-review-heading">
            <div>
              <span className="card-label">TEACHER REVIEW</span>
              <h4 id="quiz-review-heading">{selectedQuiz.title}</h4>
              <span>{selectedQuiz.question_count} {selectedQuiz.question_count === 1 ? 'question' : 'questions'}</span>
            </div>
            <QuizStatus status={selectedQuiz.status} />
          </div>

          <div className="quiz-question-list">
            {Array.isArray(selectedQuiz.source_document_ids) && selectedQuiz.source_document_ids.length > 0 && (
              <div className="quiz-source-review">
                <strong>Source PDFs</strong>
                <ul>
                  {selectedQuiz.source_document_ids.map((documentId) => {
                    const document = readyDocuments.find((item) => item.id === documentId);
                    return <li key={documentId}>{document?.original_name || 'Saved PDF source'}</li>;
                  })}
                </ul>
              </div>
            )}
            {selectedQuiz.questions.map((question) => (
              <article className="quiz-question-card" key={question.id}>
                <h5><span>Question {question.position}</span>{question.question_text}</h5>
                <ol className="quiz-option-list" type="A">
                  {question.options.map((option) => (
                    <li
                      className={option.id === question.correct_option_id ? 'quiz-option-correct' : ''}
                      key={option.id}
                    >
                      <span>{option.text}</span>
                      {option.id === question.correct_option_id && <strong>Correct answer</strong>}
                    </li>
                  ))}
                </ol>
                <div className="quiz-explanation">
                  <strong>Explanation</strong>
                  <p>{question.explanation}</p>
                </div>
              </article>
            ))}
          </div>

          {selectedQuiz.status === 'draft' && (
            <>
              {!isPublishableQuiz(selectedQuiz) && (
                <p className="course-form-error" role="alert">
                  This draft is incomplete or invalid and cannot be published. Generate a complete quiz before publishing.
                </p>
              )}
              <button
                className="primary-button teacher-create-button quiz-publish-button"
                type="button"
                onClick={() => handlePublish(selectedQuiz.id)}
                disabled={publishingQuizId === selectedQuiz.id || !isPublishableQuiz(selectedQuiz)}
              >
                {publishingQuizId === selectedQuiz.id ? 'Publishing...' : 'Publish Quiz'}
              </button>
            </>
          )}
        </section>
      )}
    </section>
  );
}
