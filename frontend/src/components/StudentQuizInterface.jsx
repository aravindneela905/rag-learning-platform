import { useEffect, useState } from 'react';
import { getQuiz, getQuizAttempt, listCourseQuizzes, listQuizAttempts, submitQuizAttempt } from '../services/quizzes.js';

function requestMessage(error) {
  if (error.status === 401) return 'Your session has expired. Please sign in again.';
  if (error.status === 403) return 'You are not enrolled in this course or cannot access this quiz.';
  if (error.status === 404) return 'This published quiz or attempt could not be found.';
  return error.message || 'Something went wrong. Please try again.';
}

export default function StudentQuizInterface({ course, onLogout }) {
  const [quizzes, setQuizzes] = useState([]);
  const [selectedQuiz, setSelectedQuiz] = useState(null);
  const [answers, setAnswers] = useState({});
  const [attemptReview, setAttemptReview] = useState(null);
  const [previousAttempts, setPreviousAttempts] = useState([]);
  const [isLoadingQuizzes, setIsLoadingQuizzes] = useState(true);
  const [isLoadingAttempts, setIsLoadingAttempts] = useState(true);
  const [isLoadingQuiz, setIsLoadingQuiz] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [loadingAttemptId, setLoadingAttemptId] = useState(null);
  const [listError, setListError] = useState('');
  const [attemptsError, setAttemptsError] = useState('');
  const [actionError, setActionError] = useState('');
  const [successMessage, setSuccessMessage] = useState('');

  async function refreshQuizzes() {
    setIsLoadingQuizzes(true);
    setListError('');
    try {
      setQuizzes(await listCourseQuizzes(course.id));
    } catch (error) {
      if (error.status === 401) onLogout();
      else setListError(requestMessage(error));
    } finally {
      setIsLoadingQuizzes(false);
    }
  }

  async function refreshAttempts() {
    setIsLoadingAttempts(true);
    setAttemptsError('');
    try {
      setPreviousAttempts(await listQuizAttempts({ courseId: course.id }));
    } catch (error) {
      if (error.status === 401) onLogout();
      else setAttemptsError(requestMessage(error));
    } finally {
      setIsLoadingAttempts(false);
    }
  }

  useEffect(() => {
    refreshQuizzes();
    refreshAttempts();
  }, [course.id]);

  async function handleOpenQuiz(quizId) {
    setIsLoadingQuiz(true);
    setActionError('');
    setSuccessMessage('');
    setAttemptReview(null);
    setAnswers({});
    try {
      setSelectedQuiz(await getQuiz(quizId));
    } catch (error) {
      if (error.status === 401) onLogout();
      else setActionError(requestMessage(error));
      setSelectedQuiz(null);
    } finally {
      setIsLoadingQuiz(false);
    }
  }

  function handleAnswer(questionId, optionId) {
    setAnswers((current) => ({ ...current, [questionId]: optionId }));
    setActionError('');
  }

  async function handleSubmit(event) {
    event.preventDefault();
    if (!selectedQuiz || isSubmitting || attemptReview) return;
    const submittedAnswers = selectedQuiz.questions.map((question) => ({
      question_id: question.id,
      option_id: answers[question.id],
    }));
    if (submittedAnswers.some((answer) => !answer.option_id)) {
      setActionError('Choose one answer for every question before submitting.');
      return;
    }
    const confirmed = window.confirm(
      'Submit this quiz now? You will see your score and answer review after submission.',
    );
    if (!confirmed) return;

    setIsSubmitting(true);
    setActionError('');
    setSuccessMessage('');
    try {
      const result = await submitQuizAttempt(selectedQuiz.id, submittedAnswers);
      setAttemptReview(result);
      setSuccessMessage(`Quiz submitted. Your score is ${result.score}%.`);
      await refreshAttempts();
    } catch (error) {
      if (error.status === 401) onLogout();
      else setActionError(requestMessage(error));
    } finally {
      setIsSubmitting(false);
    }
  }

  function handleRetake() {
    setAnswers({});
    setAttemptReview(null);
    setActionError('');
    setSuccessMessage('');
  }

  async function handleViewAttempt(quizId, attemptId) {
    setLoadingAttemptId(attemptId);
    setActionError('');
    try {
      const quiz = selectedQuiz?.id === quizId ? selectedQuiz : await getQuiz(quizId);
      const review = await getQuizAttempt(quizId, attemptId);
      setSelectedQuiz(quiz);
      setAnswers({});
      setAttemptReview(review);
      setSuccessMessage('Showing your saved attempt review.');
    } catch (error) {
      if (error.status === 401) onLogout();
      else setActionError(requestMessage(error));
    } finally {
      setLoadingAttemptId(null);
    }
  }

  const canSubmit = selectedQuiz
    && selectedQuiz.questions.length > 0
    && selectedQuiz.questions.every((question) => Boolean(answers[question.id]));
  const reviewByQuestionId = new Map(
    (attemptReview?.questions || []).map((question) => [question.question_id, question]),
  );

  return (
    <section className="course-section student-quiz-section" aria-labelledby="student-quizzes-heading">
      <div className="course-section-heading">
        <div>
          <span className="card-label">CHECK YOUR LEARNING</span>
          <h3 id="student-quizzes-heading">Course Quizzes</h3>
        </div>
        <span className="course-count">{quizzes.length}</span>
      </div>

      <div className="student-quiz-layout">
        <aside className="student-quiz-list" aria-label="Published quizzes">
          {isLoadingQuizzes ? (
            <p className="course-state" role="status">Loading published quizzes...</p>
          ) : listError ? (
            <div className="course-state course-state-error" role="alert">
              <p>{listError}</p>
              <button className="course-retry-button" type="button" onClick={refreshQuizzes}>Try again</button>
            </div>
          ) : quizzes.length === 0 ? (
            <p className="course-state">There are no published quizzes for this course yet.</p>
          ) : (
            <div className="quiz-list">
              {quizzes.map((quiz) => (
                <button
                  type="button"
                  className={`student-quiz-list-item${selectedQuiz?.id === quiz.id ? ' student-quiz-list-item-active' : ''}`}
                  key={quiz.id}
                  onClick={() => handleOpenQuiz(quiz.id)}
                  disabled={isLoadingQuiz}
                  aria-pressed={selectedQuiz?.id === quiz.id}
                >
                  <span>{quiz.title}</span>
                  <small>{quiz.question_count} {quiz.question_count === 1 ? 'question' : 'questions'}</small>
                </button>
              ))}
            </div>
          )}

          <section className="student-quiz-attempts" aria-labelledby="previous-attempts-heading">
            <h5 id="previous-attempts-heading">Your previous attempts</h5>
            {isLoadingAttempts ? (
              <p className="course-state" role="status">Loading previous attempts...</p>
            ) : attemptsError ? (
              <div className="course-state course-state-error" role="alert">
                <p>{attemptsError}</p>
                <button className="course-retry-button" type="button" onClick={refreshAttempts}>Try again</button>
              </div>
            ) : previousAttempts.length === 0 ? (
              <p className="course-state">You have not submitted a quiz in this course yet.</p>
            ) : (
              <div className="student-attempt-list">
                {previousAttempts.map((attempt) => (
                  <button
                    className="student-attempt-button"
                    type="button"
                    key={attempt.id}
                    onClick={() => handleViewAttempt(attempt.quiz_id, attempt.id)}
                    disabled={loadingAttemptId === attempt.id}
                  >
                    <span>{attempt.quiz_title}</span>
                    <small>{attempt.score}% · {attempt.total_questions} questions · {new Date(attempt.submitted_at).toLocaleDateString()}</small>
                    {loadingAttemptId === attempt.id ? ' · Loading...' : ' · Review'}
                  </button>
                ))}
              </div>
            )}
          </section>
        </aside>

        <div className="student-quiz-content" aria-live="polite">
          {isLoadingQuiz ? (
            <p className="course-state" role="status">Opening quiz...</p>
          ) : !selectedQuiz ? (
            <p className="course-state">Select a published quiz to get started.</p>
          ) : (
            <>
              <div className="student-quiz-heading">
                <div>
                  <h4>{selectedQuiz.title}</h4>
                  <p>{selectedQuiz.questions.length} {selectedQuiz.questions.length === 1 ? 'question' : 'questions'}</p>
                </div>
                {attemptReview && (
                  <div className="student-quiz-score" role="status">
                    <strong>{attemptReview.score}%</strong>
                    <span>{attemptReview.correct_count} of {attemptReview.total_questions} correct</span>
                  <small>Score calculated after submission</small>
                  </div>
                )}
              </div>

              {successMessage && <p className="course-message" role="status">{successMessage}</p>}
              {actionError && <p className="course-form-error" role="alert">{actionError}</p>}

              <form className="student-quiz-form" onSubmit={handleSubmit}>
                {attemptReview && (
                  <div className="student-review-heading">
                    <div>
                      <strong>Answer review</strong>
                      <span>Submitted {new Date(attemptReview.submitted_at).toLocaleString()}</span>
                    </div>
                  </div>
                )}
                {selectedQuiz.questions.map((question) => {
                  const review = reviewByQuestionId.get(question.id);
                  const selectedOptionId = review?.selected_option_id || answers[question.id] || '';
                  return (
                    <fieldset className="student-quiz-question" key={question.id}>
                      <legend><span>Question {question.position}</span>{question.question_text}</legend>
                      <div className="student-quiz-options">
                        {question.options.map((option) => {
                          const isCorrect = Boolean(review && option.id === review.correct_option_id);
                          const isSelectedIncorrect = Boolean(
                            review && option.id === review.selected_option_id && !review.is_correct,
                          );
                          return (
                            <label
                              className={`student-quiz-option${selectedOptionId === option.id && !review ? ' student-quiz-option-selected' : ''}${isCorrect ? ' student-quiz-option-correct' : ''}${isSelectedIncorrect ? ' student-quiz-option-incorrect' : ''}`}
                              key={option.id}
                            >
                              <input
                                type="radio"
                                name={`quiz-question-${question.id}`}
                                value={option.id}
                                checked={selectedOptionId === option.id}
                                onChange={() => handleAnswer(question.id, option.id)}
                                disabled={Boolean(attemptReview) || isSubmitting}
                              />
                              <span>{option.text}</span>
                              {isCorrect && <strong>Correct answer</strong>}
                              {review?.selected_option_id === option.id && <strong>Your answer</strong>}
                            </label>
                          );
                        })}
                      </div>
                      {review && (
                        <div className="student-quiz-explanation">
                          <strong>{review.is_correct ? 'Correct' : 'Review'}</strong>
                          <p>{review.explanation}</p>
                        </div>
                      )}
                    </fieldset>
                  );
                })}

                {attemptReview ? (
                  <button className="primary-button teacher-create-button" type="button" onClick={handleRetake}>
                    Retake Quiz
                  </button>
                ) : (
                  <button className="primary-button teacher-create-button" type="submit" disabled={!canSubmit || isSubmitting}>
                    {isSubmitting ? 'Submitting...' : 'Submit Quiz'}
                  </button>
                )}
              </form>


            </>
          )}
        </div>
      </div>
    </section>
  );
}
