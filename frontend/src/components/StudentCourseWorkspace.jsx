import { useState } from 'react';
import StudentQuizInterface from './StudentQuizInterface.jsx';
import StudyAssistant from './StudyAssistant.jsx';

export default function StudentCourseWorkspace({ course, onClose, onLogout }) {
  const [activeTab, setActiveTab] = useState('assistant');

  return (
    <div className="student-course-workspace">
      <div className="student-workspace-toolbar">
        {activeTab === 'quizzes' ? (
          <button className="assistant-back-button" type="button" onClick={onClose}>Back to courses</button>
        ) : (
          <span className="student-workspace-label">COURSE WORKSPACE</span>
        )}
        <div className="student-workspace-tabs" role="tablist" aria-label={`${course.title} workspace`}>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'assistant'}
            className={activeTab === 'assistant' ? 'student-workspace-tab-active' : ''}
            onClick={() => setActiveTab('assistant')}
          >
            Study Assistant
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'quizzes'}
            className={activeTab === 'quizzes' ? 'student-workspace-tab-active' : ''}
            onClick={() => setActiveTab('quizzes')}
          >
            Quizzes
          </button>
        </div>
      </div>
      {activeTab === 'assistant' ? (
        <StudyAssistant course={course} onClose={onClose} onLogout={onLogout} />
      ) : (
        <StudentQuizInterface course={course} onLogout={onLogout} />
      )}
    </div>
  );
}
