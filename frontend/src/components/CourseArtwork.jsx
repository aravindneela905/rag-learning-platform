import { useEffect, useState } from 'react';

const ARTWORK_BASE = `${import.meta.env.BASE_URL}assets/course-artwork/`;
const ARTWORK = {
  'agentic-ai': { label: 'Agentic AI', file: 'agentic-ai.webp' },
  'prompt-engineering': { label: 'Prompt Engineering', file: 'prompt-engineering.webp' },
  rag: { label: 'Retrieval-Augmented Generation', file: 'rag.webp' },
  nlp: { label: 'Natural Language Processing', file: 'nlp.webp' },
  llm: { label: 'Large Language Models', file: 'llm.webp' },
  databricks: { label: 'Databricks', file: 'databricks.webp' },
  'system-design': { label: 'System Design', file: 'system-design.webp' },
  'data-science': { label: 'Data Science', file: 'data-science.webp' },
  'machine-learning': { label: 'Machine Learning', file: 'machine-learning.webp' },
  'cloud-computing': { label: 'Cloud Computing', file: 'cloud-computing.webp' },
  sql: { label: 'SQL and databases', file: 'sql.webp' },
  python: { label: 'Python', file: 'python.webp' },
  default: { label: 'Learning', file: 'default.webp' },
};

function artworkUrl(artwork) {
  return `${ARTWORK_BASE}${artwork.file}`;
}

export function inferCourseSubject(course = {}) {
  const title = typeof course?.title === 'string' ? course.title : '';
  const description = typeof course?.description === 'string' ? course.description : '';
  const text = `${title} ${description}`.normalize('NFKC').toLowerCase();

  // Resolve named subjects and platforms before their broader topics.
  if (/\bdatabricks\b/.test(text)) return 'databricks';
  if (/\bsystem[\s_-]+design\b|\bsoftware[\s_-]+architecture\b/.test(text)) return 'system-design';
  if (/\bprompt[\s_-]+engineering\b/.test(text)) return 'prompt-engineering';
  if (/\b(?:agentic[\s_-]*(?:ai|systems?)|ai[\s_-]+agents?|autonomous[\s_-]+agents?)\b/.test(text)) {
    return 'agentic-ai';
  }
  if (/\b(?:retrieval[\s_-]*augmented[\s_-]+generation|rag)\b/.test(text)) return 'rag';
  if (/\b(?:natural[\s_-]+language[\s_-]+processing|nlp)\b/.test(text)) return 'nlp';
  if (/\b(?:large[\s_-]+language[\s_-]+models?|llms?)\b/.test(text)) return 'llm';

  // Keep the existing priority for overlapping broad subjects.
  if (/\b(?:generative[\s_-]?(?:ai|artificial[\s_-]?intelligence)|gen[\s_-]?ai)\b/.test(text)) {
    return 'generative-ai';
  }
  if (/\bdata[\s_-]?science\b/.test(text)) return 'data-science';
  if (/\b(?:machine[\s_-]?learning|deep[\s_-]?learning|neural\s+networks?|ml)\b/.test(text)) {
    return 'machine-learning';
  }
  if (/\b(?:artificial[\s_-]?intelligence|ai)\b/.test(text)) return 'artificial-intelligence';
  if (/\b(?:cloud(?:[\s_-]?computing|[\s_-]+(?:platform|infrastructure|native))?|aws|azure|gcp|google[\s_-]?cloud)\b/.test(text)) {
    return 'cloud-computing';
  }
  if (/\breact(?:\.js|js)?\b/.test(text)) return 'react';
  if (/\bjava\b/.test(text)) return 'java';
  if (/\b(?:sql|database|databases|mysql|postgres(?:ql)?|sqlite)\b/.test(text)) return 'sql';
  if (/\b(?:web[\s_-]?development|front[\s_-]?end|html|css|javascript|vite)\b/.test(text)) {
    return 'web-development';
  }
  if (/\bpython\b/.test(text)) return 'python';
  return 'default';
}

function FallbackMark() {
  return (
    <svg viewBox="0 0 48 48" aria-hidden="true" focusable="false">
      <path d="M8 10.5c5.8-2.4 10.9-1.8 16 1.3v26c-5.1-3.1-10.2-3.7-16-1.3z" />
      <path d="M40 10.5c-5.8-2.4-10.9-1.8-16 1.3v26c5.1-3.1 10.2-3.7 16-1.3z" />
      <path d="M24 12v26" />
    </svg>
  );
}

export default function CourseArtwork({ course = null, className = '' }) {
  const subject = inferCourseSubject(course);
  const artwork = ARTWORK[subject] || ARTWORK.default;
  const primarySrc = artworkUrl(artwork);
  const fallbackSrc = artworkUrl(ARTWORK.default);
  const [stage, setStage] = useState('primary');

  useEffect(() => setStage('primary'), [primarySrc]);

  if (stage === 'failed') {
    return (
      <div className={`course-artwork course-artwork-fallback ${className}`} role="img" aria-label={`${artwork.label} course artwork`}>
        <FallbackMark />
        <span>{artwork.label}</span>
      </div>
    );
  }

  const src = stage === 'fallback' ? fallbackSrc : primarySrc;
  return (
    <div className={`course-artwork ${className}`} role="img" aria-label={`${artwork.label} course artwork`}>
      <img
        src={src}
        alt=""
        loading="lazy"
        decoding="async"
        onError={() => {
          if (stage === 'primary' && subject !== 'default') setStage('fallback');
          else setStage('failed');
        }}
      />
    </div>
  );
}
