import { useEffect, useState } from 'react';
import { enrollInCourse, listAvailableCourses } from '../services/courses.js';
import StudentCourseWorkspace from './StudentCourseWorkspace.jsx';
import TeacherDashboard from './TeacherDashboard.jsx';
import CourseArtwork from './CourseArtwork.jsx';
import StudentAvatar from './StudentAvatar.jsx';

function courseRequestMessage(error, action) {
  if (error.status === 401) return 'Your session has expired. Please sign in again.';
  if (error.status === 403) return 'Your account does not have permission to access courses.';
  if (error.status === 409 && action === 'enroll') {
    return 'You are already enrolled. Your course list has been refreshed.';
  }
  return error.message || 'Something went wrong. Please try again.';
}

function CourseCard({ course, enrolled, busy, onEnroll, onOpenChat }) {
  return (
    <article className="course-card">
      <CourseArtwork course={course} className="course-card-artwork" />
      <div className="course-card-copy">
        <h4>{course.title}</h4>
        <p>{course.description || 'No course description provided.'}</p>
      </div>
      {enrolled ? (
        <div className="course-card-actions">
          <button className="course-enrolled-button" type="button" disabled aria-label={`${course.title}: enrolled`}>
            ✓ Enrolled
          </button>
          <button className="course-chat-button" type="button" onClick={() => onOpenChat(course)}>
            Open AI Study Assistant
          </button>
        </div>
      ) : (
        <button
          className="course-enroll-button"
          type="button"
          onClick={() => onEnroll(course)}
          disabled={busy}
        >
          {busy ? 'Enrolling...' : 'Enroll'}
        </button>
      )}
    </article>
  );
}

function StudentDashboard({ user, onLogout }) {
  const [courses, setCourses] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [actionMessage, setActionMessage] = useState('');
  const [enrollingId, setEnrollingId] = useState(null);
  const [activeCourse, setActiveCourse] = useState(null);

  async function refreshCourses(showLoading = false) {
    if (showLoading) setIsLoading(true);
    setLoadError('');
    try {
      setCourses(await listAvailableCourses());
    } catch (error) {
      if (error.status === 401) {
        onLogout();
        return;
      }
      setLoadError(courseRequestMessage(error, 'list'));
    } finally {
      if (showLoading) setIsLoading(false);
    }
  }

  useEffect(() => {
    refreshCourses(true);
  }, []);

  async function handleEnroll(course) {
    setEnrollingId(course.id);
    setActionMessage('');
    try {
      const enrolledCourse = await enrollInCourse(course.id);
      setCourses((current) => current.map((item) => (
        item.id === enrolledCourse.id ? enrolledCourse : item
      )));
      setActionMessage(`You are now enrolled in ${enrolledCourse.title}.`);
      await refreshCourses();
    } catch (error) {
      if (error.status === 401) {
        onLogout();
        return;
      }
      if (error.status === 409) {
        setActionMessage(courseRequestMessage(error, 'enroll'));
        await refreshCourses();
      } else {
        setActionMessage(courseRequestMessage(error, 'enroll'));
      }
    } finally {
      setEnrollingId(null);
    }
  }

  const enrolledCourses = courses.filter((course) => course.is_enrolled);
  const availableCourses = courses.filter((course) => !course.is_enrolled);

  if (activeCourse) {
    return <StudentCourseWorkspace
      course={activeCourse}
      onClose={() => setActiveCourse(null)}
      onLogout={onLogout}
    />;
  }

  return (
    <>
      <div className="dashboard-intro">
        <span className="eyebrow">STUDENT SPACE</span>
        <h2>Welcome to your learning space.</h2>
        <p>Find a course to join or continue learning in one of your courses.</p>
      </div>

      <div className="course-dashboard">
        <section className="course-section" aria-labelledby="my-courses-heading">
          <div className="course-section-heading">
            <div>
              <span className="card-label">YOUR LEARNING</span>
              <h3 id="my-courses-heading">My Courses</h3>
            </div>
            <span className="course-count">{enrolledCourses.length}</span>
          </div>
          {isLoading ? (
            <p className="course-state" role="status">Loading your courses...</p>
          ) : loadError ? (
            <div className="course-state course-state-error" role="alert">
              <p>{loadError}</p>
              <button className="course-retry-button" type="button" onClick={() => refreshCourses(true)}>Try again</button>
            </div>
          ) : enrolledCourses.length === 0 ? (
            <p className="course-state">You have not enrolled in a course yet.</p>
          ) : (
            <div className="course-list">
              {enrolledCourses.map((course) => (
                <CourseCard
                  key={course.id}
                  course={course}
                  enrolled
                  onOpenChat={setActiveCourse}
                />
              ))}
            </div>
          )}
        </section>

        <section className="course-section" aria-labelledby="explore-courses-heading">
          <div className="course-section-heading">
            <div>
              <span className="card-label">DISCOVER</span>
              <h3 id="explore-courses-heading">Explore Courses</h3>
            </div>
            <span className="course-count">{availableCourses.length}</span>
          </div>
          {actionMessage && <p className="course-message" role="status">{actionMessage}</p>}
          {isLoading ? (
            <p className="course-state" role="status">Loading available courses...</p>
          ) : loadError ? (
            <p className="course-state">Available courses could not be loaded.</p>
          ) : availableCourses.length === 0 ? (
            <p className="course-state">There are no other courses to explore right now.</p>
          ) : (
            <div className="course-list">
              {availableCourses.map((course) => (
                <CourseCard
                  key={course.id}
                  course={course}
                  busy={enrollingId === course.id}
                  onEnroll={handleEnroll}
                />
              ))}
            </div>
          )}
        </section>

        <article className="dashboard-card student-account-card">
          <span className="card-label">ACCOUNT</span>
          <div className="student-account-profile">
            <StudentAvatar userId={user.id} name={user.full_name} email={user.email} size={52} />
            <div>
              <h3>{user.full_name || user.email}</h3>
              {user.full_name && <p>{user.email}</p>}
              <p>Your student account is active.</p>
            </div>
          </div>
          <span className="account-status"><span /> Active student</span>
        </article>
      </div>
    </>
  );
}

export default function Dashboard({ user, onLogout }) {
  const roleName = user.role === 'teacher' ? 'Teacher' : 'Student';

  return (
    <main className="dashboard-page">
      <header className="dashboard-header">
        <a className="brand" href="/" aria-label="Learnwell home">
          <span className="brand-mark" aria-hidden="true">R</span>
          <span>Learnwell</span>
        </a>
        <div className="header-account">
          <span className="role-pill">{roleName}</span>
          <button className="logout-button" type="button" onClick={onLogout}>Sign out</button>
        </div>
      </header>
      <section className="dashboard-content">
        {user.role === 'teacher'
          ? <TeacherDashboard user={user} onLogout={onLogout} />
          : <StudentDashboard user={user} onLogout={onLogout} />}
      </section>
      <footer className="dashboard-footer">Learnwell | A focused space for teaching and learning</footer>
    </main>
  );
}
