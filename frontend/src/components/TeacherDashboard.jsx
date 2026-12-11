import { useEffect, useState } from 'react';
import { createCourse, listMyCourses } from '../services/courses.js';
import CourseWorkspace from './CourseWorkspace.jsx';

function errorMessage(error) {
  if (error.status === 401) return 'Your session has expired. Please sign in again.';
  if (error.status === 403) return 'Only the owning teacher can manage these courses.';
  return error.message || 'Something went wrong. Please try again.';
}

export default function TeacherDashboard({ user, onLogout }) {
  const [courses, setCourses] = useState([]);
  const [selectedCourse, setSelectedCourse] = useState(null);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [isCreating, setIsCreating] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [formError, setFormError] = useState('');
  const [successMessage, setSuccessMessage] = useState('');

  async function refreshCourses() {
    setIsLoading(true);
    setLoadError('');
    try {
      setCourses(await listMyCourses());
    } catch (error) {
      if (error.status === 401) onLogout();
      else setLoadError(errorMessage(error));
    } finally {
      setIsLoading(false);
    }
  }

  useEffect(() => {
    refreshCourses();
  }, []);

  async function handleCreateCourse(event) {
    event.preventDefault();
    if (!title.trim() || isCreating) return;
    setIsCreating(true);
    setFormError('');
    setSuccessMessage('');
    try {
      const course = await createCourse({ title: title.trim(), description: description.trim() || null });
      setCourses((current) => [course, ...current.filter((item) => item.id !== course.id)]);
      setTitle('');
      setDescription('');
      setSuccessMessage(`Created “${course.title}”.`);
    } catch (error) {
      if (error.status === 401) onLogout();
      else setFormError(errorMessage(error));
    } finally {
      setIsCreating(false);
    }
  }

  if (selectedCourse) {
    return (
      <CourseWorkspace
        course={selectedCourse}
        onBack={() => setSelectedCourse(null)}
        onLogout={onLogout}
      />
    );
  }

  return (
    <>
      <div className="dashboard-intro">
        <span className="eyebrow">TEACHER SPACE</span>
        <h2>Welcome to your teaching space.</h2>
        <p>Create courses and organize the learning materials your students will use.</p>
      </div>

      <div className="teacher-dashboard-grid">
        <section className="course-section" aria-labelledby="teacher-courses-heading">
          <div className="course-section-heading">
            <div>
              <span className="card-label">YOUR CLASSROOM</span>
              <h3 id="teacher-courses-heading">Your Courses</h3>
            </div>
            <span className="course-count">{courses.length}</span>
          </div>
          {isLoading ? (
            <p className="course-state" role="status">Loading your courses...</p>
          ) : loadError ? (
            <div className="course-state course-state-error" role="alert">
              <p>{loadError}</p>
              <button className="course-retry-button" type="button" onClick={refreshCourses}>Try again</button>
            </div>
          ) : courses.length === 0 ? (
            <p className="course-state">You have not created a course yet. Create one to add learning materials.</p>
          ) : (
            <div className="course-list">
              {courses.map((course) => (
                <article className="course-card teacher-course-card" key={course.id}>
                  <div className="course-card-copy">
                    <h4>{course.title}</h4>
                    <p>{course.description || 'No course description provided.'}</p>
                    <span className="teacher-course-date">
                      Created {new Date(course.created_at).toLocaleDateString()}
                    </span>
                  </div>
                  <button className="course-chat-button" type="button" onClick={() => setSelectedCourse(course)}>
                    Manage course
                  </button>
                </article>
              ))}
            </div>
          )}
        </section>

        <section className="course-section" aria-labelledby="create-course-heading">
          <div className="course-section-heading">
            <div>
              <span className="card-label">GET STARTED</span>
              <h3 id="create-course-heading">Create a Course</h3>
            </div>
          </div>
          {successMessage && <p className="course-message" role="status">{successMessage}</p>}
          {formError && <p className="course-form-error" role="alert">{formError}</p>}
          <form className="teacher-course-form" onSubmit={handleCreateCourse}>
            <label htmlFor="course-title">Course title</label>
            <input
              id="course-title"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              maxLength={200}
              required
              placeholder="e.g. Introduction to Biology"
            />
            <label htmlFor="course-description">Description <span>(optional)</span></label>
            <textarea
              id="course-description"
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              maxLength={5000}
              rows={4}
              placeholder="What will students learn in this course?"
            />
            <button className="primary-button teacher-create-button" type="submit" disabled={isCreating || !title.trim()}>
              {isCreating ? 'Creating course...' : 'Create Course'}
            </button>
          </form>
        </section>

        <article className="dashboard-card student-account-card">
          <span className="card-label">ACCOUNT</span>
          <h3>{user.full_name || user.email}</h3>
          {user.full_name && <p>{user.email}</p>}
          <p>Your teacher account is active.</p>
          <span className="account-status"><span /> Active teacher</span>
        </article>
      </div>
    </>
  );
}
