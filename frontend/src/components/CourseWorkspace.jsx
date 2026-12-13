import { useEffect, useRef, useState } from 'react';
import { deleteCourseDocument, listCourseDocuments, uploadCourseDocument } from '../services/documents.js';
import QuizManagement from './QuizManagement.jsx';
import CourseAttemptMonitoring from './CourseAttemptMonitoring.jsx';
import CourseArtwork from './CourseArtwork.jsx';

function requestMessage(error) {
  if (error.status === 401) return 'Your session has expired. Please sign in again.';
  if (error.status === 403) return 'You do not have permission to manage this course.';
  if (error.status === 404) return 'This course could not be found.';
  return error.message || 'Something went wrong. Please try again.';
}

function statusLabel(status) {
  return status.charAt(0).toUpperCase() + status.slice(1);
}

export default function CourseWorkspace({ course, onBack, onLogout }) {
  const [documents, setDocuments] = useState([]);
  const [selectedFile, setSelectedFile] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isUploading, setIsUploading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [uploadError, setUploadError] = useState('');
  const [successMessage, setSuccessMessage] = useState('');
  const [deleteMessage, setDeleteMessage] = useState('');
  const [deleteError, setDeleteError] = useState('');
  const [deletingDocumentId, setDeletingDocumentId] = useState(null);
  const [documentRefreshVersion, setDocumentRefreshVersion] = useState(0);
  const fileInputRef = useRef(null);

  async function refreshDocuments(showLoading = false) {
    if (showLoading) setIsLoading(true);
    setLoadError('');
    try {
      setDocuments(await listCourseDocuments(course.id));
    } catch (error) {
      if (error.status === 401) onLogout();
      else setLoadError(requestMessage(error));
    } finally {
      if (showLoading) setIsLoading(false);
    }
  }

  useEffect(() => {
    refreshDocuments(true);
  }, [course.id]);

  async function handleUpload(event) {
    event.preventDefault();
    if (!selectedFile || isUploading) return;
    setIsUploading(true);
    setUploadError('');
    setSuccessMessage('');
    let shouldRefresh = true;
    let uploadSucceeded = false;
    try {
      const uploaded = await uploadCourseDocument(course.id, selectedFile);
      uploadSucceeded = true;
      setSuccessMessage(`Uploaded ${uploaded.original_name} (${uploaded.pages_extracted} pages processed).`);
      setSelectedFile(null);
      if (fileInputRef.current) fileInputRef.current.value = '';
    } catch (error) {
      if (error.status === 401) {
        shouldRefresh = false;
        onLogout();
      } else {
        setUploadError(requestMessage(error));
      }
    } finally {
      if (shouldRefresh) {
        await refreshDocuments();
        if (uploadSucceeded) setDocumentRefreshVersion((version) => version + 1);
      }
      setIsUploading(false);
    }
  }

  async function handleDelete(document) {
    if (deletingDocumentId) return;
    const confirmed = window.confirm(
      `Delete “${document.original_name}”? Its uploaded PDF and indexed learning content will be removed.`,
    );
    if (!confirmed) return;

    setDeletingDocumentId(document.id);
    setDeleteError('');
    setDeleteMessage('');
    try {
      await deleteCourseDocument(course.id, document.id);
      setDocuments((current) => current.filter((item) => item.id !== document.id));
      setDeleteMessage(`Deleted ${document.original_name}.`);
    } catch (error) {
      if (error.status === 401) onLogout();
      else setDeleteError(error.message || 'The PDF could not be deleted. Please try again.');
    } finally {
      setDeletingDocumentId(null);
    }
  }

  return (
    <>
      <div className="dashboard-intro">
        <button className="assistant-back-button" type="button" onClick={onBack}>Back to courses</button>
        <div className="course-workspace-heading">
          <div>
            <span className="eyebrow">COURSE WORKSPACE</span>
            <h2>{course.title}</h2>
            <p>{course.description || 'Manage the learning materials for this course.'}</p>
          </div>
          <CourseArtwork course={course} className="course-workspace-artwork" />
        </div>
      </div>

      <div className="teacher-dashboard-grid">
        <section className="course-section" aria-labelledby="materials-heading">
          <div className="course-section-heading">
            <div>
              <span className="card-label">COURSE CONTENT</span>
              <h3 id="materials-heading">Learning Materials</h3>
            </div>
            <span className="course-count">{documents.length}</span>
          </div>
          {deleteMessage && <p className="course-message" role="status">{deleteMessage}</p>}
          {deleteError && <p className="course-form-error" role="alert">{deleteError}</p>}
          {isLoading ? (
            <p className="course-state" role="status">Loading course materials...</p>
          ) : loadError ? (
            <div className="course-state course-state-error" role="alert">
              <p>{loadError}</p>
              <button className="course-retry-button" type="button" onClick={() => refreshDocuments(true)}>Try again</button>
            </div>
          ) : documents.length === 0 ? (
            <p className="course-state">No learning materials have been uploaded to this course.</p>
          ) : (
            <div className="course-list">
              {documents.map((document) => (
                <article className="course-card teacher-document-card" key={document.id}>
                  <div className="course-card-copy">
                    <h4>{document.original_name}</h4>
                    <p>Added {new Date(document.created_at).toLocaleString()}</p>
                  </div>
                  <span className={`document-status document-status-${document.status}`}>
                    {statusLabel(document.status)}
                  </span>
                  <button
                    className="document-delete-button"
                    type="button"
                    onClick={() => handleDelete(document)}
                    disabled={Boolean(deletingDocumentId)}
                    aria-label={`Delete ${document.original_name}`}
                  >
                    {deletingDocumentId === document.id ? 'Deleting...' : 'Delete'}
                  </button>
                </article>
              ))}
            </div>
          )}
        </section>

        <section className="course-section" aria-labelledby="upload-material-heading">
          <div className="course-section-heading">
            <div>
              <span className="card-label">ADD CONTENT</span>
              <h3 id="upload-material-heading">Upload a PDF</h3>
            </div>
          </div>
          {successMessage && <p className="course-message" role="status">{successMessage}</p>}
          {uploadError && <p className="course-form-error" role="alert">{uploadError}</p>}
          <form className="teacher-course-form" onSubmit={handleUpload}>
            <label htmlFor="course-pdf">PDF learning material</label>
            <input
              ref={fileInputRef}
              id="course-pdf"
              type="file"
              accept="application/pdf,.pdf"
              onChange={(event) => setSelectedFile(event.target.files?.[0] || null)}
              disabled={isUploading}
            />
            <p className="upload-help">The server validates file type, size, and readable PDF text before indexing.</p>
            <button className="primary-button teacher-create-button" type="submit" disabled={isUploading || !selectedFile}>
              {isUploading ? 'Uploading and processing...' : 'Upload PDF'}
            </button>
          </form>
        </section>

        <QuizManagement
          course={course}
          documentRefreshVersion={documentRefreshVersion}
          onLogout={onLogout}
        />
        <CourseAttemptMonitoring course={course} onLogout={onLogout} />
      </div>
    </>
  );
}
