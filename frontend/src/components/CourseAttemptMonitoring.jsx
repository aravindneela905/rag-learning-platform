import { useEffect, useState } from 'react';
import { getCourseAnalytics, removeStudentFromCourse } from '../services/courses.js';
import { listCourseQuizzes } from '../services/quizzes.js';
import StudentAvatar from './StudentAvatar.jsx';

function messageFor(error) {
  if (error.status === 401) return 'Your session has expired. Please sign in again.';
  if (error.status === 403) return 'Only the owning teacher can view course attempts.';
  return error.message || 'Could not load quiz attempts. Please try again.';
}

export default function CourseAttemptMonitoring({ course, onLogout }) {
  const [analytics, setAnalytics] = useState(null);
  const [quizzes, setQuizzes] = useState([]);
  const [quizId, setQuizId] = useState('');
  const [studentId, setStudentId] = useState('');
  const [historyStudents, setHistoryStudents] = useState([]);
  const [studentToRemove, setStudentToRemove] = useState(null);
  const [isRemovingStudent, setIsRemovingStudent] = useState(false);
  const [actionError, setActionError] = useState('');
  const [actionSuccess, setActionSuccess] = useState('');
  const [refreshKey, setRefreshKey] = useState(0);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    setHistoryStudents([]);
  }, [course.id]);

  useEffect(() => {
    let active = true;
    listCourseQuizzes(course.id)
      .then((items) => { if (active) setQuizzes(items.filter((quiz) => quiz.status === 'published')); })
      .catch((loadError) => {
        if (!active) return;
        if (loadError.status === 401) onLogout();
        else setError(messageFor(loadError));
      });
    return () => { active = false; };
  }, [course.id, onLogout]);

  useEffect(() => {
    let active = true;
    setIsLoading(true);
    setError('');
    getCourseAnalytics(course.id, { quizId, studentId })
      .then((data) => {
        if (!active) return;
        setAnalytics(data);
        setHistoryStudents((previous) => {
          const studentsById = new Map(previous.map((student) => [student.student_id, student]));
          const returnedStudents = [
            ...(data.students || []),
            ...(data.attempts || []).map((attempt) => ({
              student_id: attempt.student_id,
              full_name: attempt.student_full_name,
              email: attempt.student_email,
            })),
          ];
          returnedStudents.forEach((student) => {
            studentsById.set(student.student_id, {
              ...studentsById.get(student.student_id),
              ...student,
            });
          });
          return [...studentsById.values()];
        });
      })
      .catch((loadError) => {
        if (!active) return;
        if (loadError.status === 401) onLogout();
        else setError(messageFor(loadError));
      })
      .finally(() => { if (active) setIsLoading(false); });
    return () => { active = false; };
  }, [course.id, quizId, studentId, refreshKey, onLogout]);

  useEffect(() => {
    const intervalId = window.setInterval(() => {
      setRefreshKey((value) => value + 1);
    }, 30000);
    return () => window.clearInterval(intervalId);
  }, [course.id]);

  async function confirmRemoveStudent() {
    if (!studentToRemove || isRemovingStudent) return;
    setIsRemovingStudent(true);
    setActionError('');
    try {
      await removeStudentFromCourse(course.id, studentToRemove.student_id);
      setActionSuccess(`${studentToRemove.full_name || studentToRemove.email} was removed from this course.`);
      setStudentToRemove(null);
      setRefreshKey((value) => value + 1);
    } catch (removeError) {
      if (removeError.status === 401) onLogout();
      else setActionError(removeError.message || 'Could not remove this student. Please try again.');
    } finally {
      setIsRemovingStudent(false);
    }
  }

  return (
    <>
      <section className="course-section performance-summary-section" aria-labelledby="performance-summary-heading">
        <div className="course-section-heading">
          <div>
            <span className="card-label">COURSE SUMMARY</span>
            <h3 id="performance-summary-heading">Student Participation</h3>
          </div>
          {isLoading && <span className="course-state" role="status">Updating...</span>}
        </div>
        {error && <p className="course-form-error" role="alert">{error}</p>}
        {actionSuccess && <p className="course-form-success" role="status">{actionSuccess}</p>}
        {actionError && <p className="course-form-error" role="alert">{actionError}</p>}
        <div className="performance-summary-grid">
          <article><span>Total enrolled</span><strong>{analytics?.total_enrolled_students ?? 0}</strong></article>
          <article><span>Submitted a quiz</span><strong>{analytics?.unique_students_attempted ?? 0}</strong></article>
          <article><span>No quiz attempts</span><strong>{analytics?.students_without_attempts ?? 0}</strong></article>
          <article><span>Total submitted attempts</span><strong>{analytics?.total_submitted_attempts ?? 0}</strong></article>
        </div>
      </section>

      <section className="course-section" aria-labelledby="registered-students-heading">
        <div className="course-section-heading">
          <div>
            <span className="card-label">COURSE ROSTER</span>
            <h3 id="registered-students-heading">Registered Students</h3>
          </div>
          <span className="course-count">{analytics?.total_enrolled_students ?? 0}</span>
        </div>
        {analytics?.students.length ? (
          <div className="student-analytics-list">
            {analytics.students.map((student) => (
              <article className="student-analytics-row" key={student.student_id}>
                <div className="student-row-identity">
                  <StudentAvatar userId={student.student_id} name={student.full_name} email={student.email} size={40} />
                  <div><strong>{student.full_name || student.email}</strong><span>{student.email}</span></div>
                </div>
                <span className="course-status">Enrolled</span>
                <time dateTime={student.enrolled_at}>Enrolled {new Date(student.enrolled_at).toLocaleDateString()}</time>
                <button
                  className="remove-student-button"
                  type="button"
                  disabled={isRemovingStudent}
                  onClick={() => {
                    setActionError('');
                    setActionSuccess('');
                    setStudentToRemove(student);
                  }}
                  aria-label={`Remove ${student.full_name || student.email} from course`}
                >
                  Remove from Course
                </button>
              </article>
            ))}
          </div>
        ) : isLoading ? <p className="course-state" role="status">Loading enrolled students...</p>
          : <p className="course-state">No students are enrolled in this course.</p>}
      </section>

      <section className="course-section" aria-labelledby="quiz-participants-heading">
        <div className="course-section-heading">
          <div>
            <span className="card-label">QUIZ PARTICIPATION</span>
            <h3 id="quiz-participants-heading">Students Who Attempted Quizzes</h3>
          </div>
          <span className="course-count">{analytics?.unique_students_attempted ?? 0}</span>
        </div>
        {analytics?.students.some((student) => student.submitted_attempts > 0) ? (
          <div className="student-analytics-list">
            {analytics.students.filter((student) => student.submitted_attempts > 0).map((student) => (
              <article className="student-analytics-row student-attempt-summary" key={student.student_id}>
                <div className="student-row-identity">
                  <StudentAvatar userId={student.student_id} name={student.full_name} email={student.email} size={40} />
                  <div><strong>{student.full_name || student.email}</strong><span>{student.email}</span></div>
                </div>
                <span>{student.submitted_attempts} submitted {student.submitted_attempts === 1 ? 'attempt' : 'attempts'}</span>
                <span>Latest score: {student.latest_score == null ? '—' : `${student.latest_score}%`}</span>
                <time dateTime={student.most_recent_submission}>{student.most_recent_submission
                  ? new Date(student.most_recent_submission).toLocaleString()
                  : 'No submission date'}</time>
              </article>
            ))}
          </div>
        ) : isLoading ? <p className="course-state" role="status">Loading quiz participation...</p>
          : <p className="course-state">No enrolled students have submitted a published quiz yet.</p>}
      </section>

      <section className="course-section course-attempt-monitoring attempt-history-section" aria-labelledby="attempt-monitoring-heading">
        <div className="course-section-heading">
          <div>
            <span className="card-label">SUBMISSION RECORDS</span>
            <h3 id="attempt-monitoring-heading">Quiz Attempt History</h3>
          </div>
          <span className="course-count" aria-label="Total submitted attempts">
            {analytics?.total_submitted_attempts ?? 0}
          </span>
        </div>
        <p className="attempt-result-count" aria-live="polite">
          {isLoading ? 'Updating attempt list...' : `${analytics?.attempts.length ?? 0} shown of ${analytics?.total_submitted_attempts ?? 0} total submitted`}
        </p>
        <button className="course-retry-button" type="button" onClick={() => setRefreshKey((value) => value + 1)} disabled={isLoading}>
          Refresh attempts
        </button>
        <div className="attempt-filters">
          <label>
            Filter by quiz
            <select value={quizId} onChange={(event) => setQuizId(event.target.value)}>
              <option value="">All published quizzes</option>
              {quizzes.map((quiz) => <option key={quiz.id} value={quiz.id}>{quiz.title}</option>)}
            </select>
          </label>
          <label>
            Student history
            <select value={studentId} onChange={(event) => setStudentId(event.target.value)}>
              <option value="">All students</option>
              {historyStudents.map((student) => (
                <option key={student.student_id} value={student.student_id}>{student.full_name || student.email}</option>
              ))}
            </select>
          </label>
        </div>
        {isLoading ? <p className="course-state" role="status">Loading submitted attempts...</p>
          : error ? <p className="course-form-error" role="alert">{error}</p>
            : analytics?.attempts.length ? (
              <div className="course-attempt-list">
                {analytics.attempts.map((attempt, index) => (
                  <article className="course-attempt-row" key={`${attempt.student_id}-${attempt.quiz_id}-${attempt.submitted_at}-${index}`}>
                    <div className="course-attempt-person">
                      <StudentAvatar userId={attempt.student_id} name={attempt.student_full_name} email={attempt.student_email} size={40} />
                      <div className="course-attempt-person-details">
                        <strong>{attempt.student_full_name || attempt.student_email}</strong>
                        <span>{attempt.student_email}</span>
                      </div>
                    </div>
                    <div className="course-attempt-info">
                      <span>{attempt.quiz_title} | {attempt.course_title}</span>
                      <time dateTime={attempt.submitted_at}>{new Date(attempt.submitted_at).toLocaleString()}</time>
                    </div>
                    <b>{attempt.score} / {attempt.total_marks}</b>
                  </article>
                ))}
              </div>
            ) : <p className="course-state">No submitted quiz attempts match these filters.</p>}
      </section>

      {studentToRemove && (
        <div className="course-dialog-backdrop">
          <section
            className="course-confirm-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="remove-student-title"
            aria-describedby="remove-student-description"
          >
            <h3 id="remove-student-title">Remove student from course?</h3>
            <p id="remove-student-description">
              Are you sure you want to remove this student from this course? Their account and historical quiz records will be preserved.
            </p>
            {actionError && <p className="course-form-error" role="alert">{actionError}</p>}
            <div className="course-dialog-actions">
              <button
                className="course-dialog-cancel"
                type="button"
                disabled={isRemovingStudent}
                onClick={() => { setStudentToRemove(null); setActionError(''); }}
              >
                Cancel
              </button>
              <button
                className="course-dialog-remove"
                type="button"
                disabled={isRemovingStudent}
                onClick={confirmRemoveStudent}
              >
                {isRemovingStudent ? 'Removing...' : 'Remove Student'}
              </button>
            </div>
          </section>
        </div>
      )}
    </>
  );
}
