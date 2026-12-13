import { useEffect, useRef, useState } from 'react';
import {
  createCourse,
  deleteCourse,
  listMyCourses,
  restoreCourse,
  updateCourse,
} from '../services/courses.js';
import CourseWorkspace from './CourseWorkspace.jsx';
import CourseArtwork from './CourseArtwork.jsx';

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
  const [courseDialog, setCourseDialog] = useState(null);
  const [editTitle, setEditTitle] = useState('');
  const [editDescription, setEditDescription] = useState('');
  const [courseActionError, setCourseActionError] = useState('');
  const [courseActionMessage, setCourseActionMessage] = useState('');
  const [isSavingCourse, setIsSavingCourse] = useState(false);
  const dialogTitleRef = useRef(null);

  async function refreshCourses(showLoading = true) {
    if (showLoading) setIsLoading(true);
    setLoadError('');
    try {
      const refreshedCourses = await listMyCourses();
      setCourses((current) => {
        const currentById = new Map(current.map((course) => [course.id, course]));
        return refreshedCourses.map((course) => {
          if (Object.prototype.hasOwnProperty.call(course, 'archived_at')) return course;
          const existing = currentById.get(course.id);
          return existing && Object.prototype.hasOwnProperty.call(existing, 'archived_at')
            ? { ...course, archived_at: existing.archived_at }
            : course;
        });
      });
    } catch (error) {
      if (error.status === 401) onLogout();
      else setLoadError(errorMessage(error));
    } finally {
      if (showLoading) setIsLoading(false);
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
      setCourses((current) => [
        { ...course, archived_at: null },
        ...current.filter((item) => item.id !== course.id),
      ]);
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

  function openEditDialog(course) {
    setEditTitle(course.title);
    setEditDescription(course.description || '');
    setCourseActionError('');
    setCourseDialog({ type: 'edit', course });
  }

  function openConfirmation(type, course) {
    setCourseActionError('');
    setCourseDialog({ type, course });
  }

  function closeCourseDialog() {
    if (isSavingCourse) return;
    setCourseDialog(null);
    setCourseActionError('');
  }

  useEffect(() => {
    if (!courseDialog) return undefined;
    dialogTitleRef.current?.focus();
    function handleEscape(event) {
      if (event.key === 'Escape' && !isSavingCourse) closeCourseDialog();
    }
    window.addEventListener('keydown', handleEscape);
    return () => window.removeEventListener('keydown', handleEscape);
  }, [courseDialog, isSavingCourse]);

  function applyCourseUpdates(courseId, updates) {
    setCourses((current) => current.map((course) => (
      course.id === courseId ? { ...course, ...updates } : course
    )));
  }

  async function handleEditCourse(event) {
    event.preventDefault();
    if (!courseDialog || isSavingCourse) return;
    const normalizedTitle = editTitle.trim();
    if (!normalizedTitle) {
      setCourseActionError('Enter a course title.');
      return;
    }
    if (normalizedTitle.length > 200 || editDescription.length > 5000) {
      setCourseActionError('Course title must be 200 characters or fewer and description 5,000 characters or fewer.');
      return;
    }

    setIsSavingCourse(true);
    setCourseActionError('');
    setCourseActionMessage('');
    try {
      const updated = await updateCourse(courseDialog.course.id, {
        title: normalizedTitle,
        description: editDescription.trim() || null,
      });
      applyCourseUpdates(updated.id, updated);
      setCourseDialog(null);
      setCourseActionMessage(`Updated “${updated.title}”.`);
      await refreshCourses(false);
    } catch (error) {
      if (error.status === 401) onLogout();
      else setCourseActionError(errorMessage(error));
    } finally {
      setIsSavingCourse(false);
    }
  }

  async function handleCourseAction() {
    if (!courseDialog || isSavingCourse) return;
    const { type, course } = courseDialog;
    setIsSavingCourse(true);
    setCourseActionError('');
    setCourseActionMessage('');
    try {
      if (type === 'restore') {
        const restored = await restoreCourse(course.id);
        applyCourseUpdates(course.id, restored);
        setCourseDialog(null);
        setCourseActionMessage(`Restored “${course.title}”. It is available for student enrollment again.`);
      } else if (type === 'delete') {
        await deleteCourse(course.id);
        setCourses((current) => current.filter((item) => item.id !== course.id));
        setCourseDialog(null);
        setCourseActionMessage(`Permanently deleted “${course.title}”.`);
      }
      await refreshCourses(false);
    } catch (error) {
      if (error.status === 401) onLogout();
      else if (error.status === 409 && type === 'delete') {
        setCourseActionError('This course contains student or learning history and cannot be deleted.');
      } else if (error.status === 409 && type === 'restore' && /already active/i.test(error.message)) {
        applyCourseUpdates(course.id, { archived_at: null });
        setCourseDialog(null);
        setCourseActionMessage(`“${course.title}” is already active. Its status has been refreshed.`);
        await refreshCourses(false);
      } else {
        setCourseActionError(errorMessage(error));
      }
    } finally {
      setIsSavingCourse(false);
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
          {courseActionMessage && <p className="course-message" role="status">{courseActionMessage}</p>}
          {courseActionError && !courseDialog && <p className="course-form-error" role="alert">{courseActionError}</p>}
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
                  <CourseArtwork course={course} className="course-card-artwork" />
                  <div className="course-card-copy">
                    <div className="teacher-course-title-row">
                      <h4>{course.title}</h4>
                      <span className={`course-lifecycle-status ${!Object.prototype.hasOwnProperty.call(course, 'archived_at') ? 'course-lifecycle-status-unknown' : course.archived_at ? 'course-lifecycle-status-archived' : 'course-lifecycle-status-active'}`}>
                        {!Object.prototype.hasOwnProperty.call(course, 'archived_at') ? 'Status unavailable' : course.archived_at ? 'Archived' : 'Active'}
                      </span>
                    </div>
                    <p>{course.description || 'No course description provided.'}</p>
                    <span className="teacher-course-date">
                      Created {new Date(course.created_at).toLocaleDateString()}
                    </span>
                  </div>
                  <div className="teacher-course-actions" aria-label={`Actions for ${course.title}`}>
                    <button className="teacher-course-action" type="button" onClick={() => openEditDialog(course)} disabled={isSavingCourse}>
                      Edit Course
                    </button>
                    <button className="course-chat-button" type="button" onClick={() => setSelectedCourse(course)}>
                      Manage course
                    </button>
                    {course.archived_at && (
                      <button className="teacher-course-action teacher-course-action-primary" type="button" onClick={() => openConfirmation('restore', course)} disabled={isSavingCourse}>
                        Restore
                      </button>
                    )}
                    <button className="teacher-course-action teacher-course-action-danger" type="button" onClick={() => openConfirmation('delete', course)} disabled={isSavingCourse}>
                      Delete
                    </button>
                  </div>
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
      {courseDialog && (
        <div
          className="course-dialog-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) closeCourseDialog();
          }}
        >
          {courseDialog.type === 'edit' ? (
            <form
              className="course-confirm-dialog teacher-course-dialog"
              role="dialog"
              aria-modal="true"
              aria-labelledby="edit-course-title"
              onSubmit={handleEditCourse}
            >
              <h3 id="edit-course-title" ref={dialogTitleRef} tabIndex={-1}>Edit Course</h3>
              <p>Update the title and description. Student enrollments and course history stay attached to this course.</p>
              {courseActionError && <p className="course-form-error" role="alert">{courseActionError}</p>}
              <div className="teacher-course-form">
                <label htmlFor="edit-course-name">Course title</label>
                <input
                  id="edit-course-name"
                  autoFocus
                  value={editTitle}
                  onChange={(event) => setEditTitle(event.target.value)}
                  maxLength={200}
                  required
                  disabled={isSavingCourse}
                />
                <label htmlFor="edit-course-description">Description <span>(optional)</span></label>
                <textarea
                  id="edit-course-description"
                  value={editDescription}
                  onChange={(event) => setEditDescription(event.target.value)}
                  maxLength={5000}
                  rows={4}
                  disabled={isSavingCourse}
                />
              </div>
              <div className="course-dialog-actions">
                <button className="course-dialog-cancel" type="button" onClick={closeCourseDialog} disabled={isSavingCourse}>Cancel</button>
                <button className="course-dialog-confirm" type="submit" disabled={isSavingCourse || !editTitle.trim()}>
                  {isSavingCourse ? 'Saving...' : 'Save changes'}
                </button>
              </div>
            </form>
          ) : (
            <section
              className="course-confirm-dialog teacher-course-dialog"
              role="dialog"
              aria-modal="true"
              aria-labelledby="course-action-title"
              aria-describedby="course-action-description"
            >
              <h3 id="course-action-title" ref={dialogTitleRef} tabIndex={-1}>
                {courseDialog.type === 'restore' ? 'Restore this course?' : 'Permanently delete this course?'}
              </h3>
              <p id="course-action-description">
                {courseDialog.type === 'restore'
                  ? 'This course will become available for students to discover and enroll in again.'
                    : 'Deletion cannot be undone. Only courses with no enrollments or learning history can be deleted.'}
              </p>
              {courseActionError && <p className="course-form-error" role="alert">{courseActionError}</p>}
              <div className="course-dialog-actions">
                <button className="course-dialog-cancel" type="button" onClick={closeCourseDialog} disabled={isSavingCourse}>Cancel</button>
                <button
                  className={courseDialog.type === 'delete' ? 'course-dialog-remove' : 'course-dialog-confirm'}
                  type="button"
                  onClick={handleCourseAction}
                  disabled={isSavingCourse}
                >
                  {isSavingCourse
                    ? courseDialog.type === 'restore' ? 'Restoring...' : 'Deleting...'
                    : courseDialog.type === 'restore' ? 'Restore Course' : 'Permanently Delete'}
                </button>
              </div>
            </section>
          )}
        </div>
      )}
    </>
  );
}
