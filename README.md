# RAG Learning Platform

A learning platform scaffold using React, FastAPI, SQLite, Sentence Transformers, ChromaDB, LangChain, and Ollama. The backend foundation and initial database schema are in place; learning features have not been implemented.

## Planned architecture

- `frontend/`: React browser application.
- `backend/`: FastAPI application and Python services.
- `database/`: Local development database and vector-store data (generated at runtime, not committed).
- `tests/`: Backend and frontend test locations.
- `docs/`: Architecture and development notes.

PDF upload and selectable-text extraction are implemented in the backend. Semantic chunking, retrieval-augmented chat, quiz generation, and dashboards are planned features.

## Prerequisites

- Python 3.12 (recommended for compatibility with the AI dependencies)
- Node.js and npm
- Git
- Ollama is optional during initial scaffolding; it will be needed for local model inference later.

## Getting started

### Backend and SQLite

From the repository root, create and activate a Python 3.12 virtual environment, then install the backend package and dependencies:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .\backend
```

Start the backend:

```powershell
uvicorn app.main:app --reload --app-dir backend
```

The API is available at `http://127.0.0.1:8000`, with interactive API documentation at `/docs`. `GET /health` checks that the API can connect to SQLite. On startup, SQLAlchemy creates `database/learning_platform.db` and the initial relational tables if they do not already exist.

The database URL defaults to the local SQLite file. To override it, set `RAG_DATABASE_URL` in the environment or in a root `.env` file. The current schema is declared in `backend/app/models/entities.py`. For this first local setup, tables are created with SQLAlchemy `create_all`; introduce database migrations before changing the schema of a deployed database.

### Authentication

Copy `.env.example` to `.env` and replace the JWT secret with a random value. Registration creates student accounts only; teacher accounts must be provisioned separately. The login endpoint accepts OAuth2 form fields, with the account email sent as `username`:

```text
POST /api/v1/auth/register  (JSON: email, password)
POST /api/v1/auth/login     (form: username, password)
GET  /api/v1/auth/me        (Authorization: Bearer <access_token>)
```

Access tokens expire after 30 minutes by default. If no secret is configured, the backend generates a temporary random secret at startup, so tokens stop working after a restart. Set a private, stable `RAG_JWT_SECRET_KEY` in `.env` to keep tokens verifiable across restarts. The `/docs` page includes a **Authorize** button for trying protected routes.

For local React development, CORS allows the Vite origins `http://localhost:5173` and `http://127.0.0.1:5173`. Set `RAG_CORS_ORIGINS` to a JSON array of trusted origins when the frontend uses a different address.

### PDF upload and extraction

Upload a PDF with a bearer token to `POST /api/v1/courses/{course_id}/documents`, using the multipart form field `file`. The authenticated account must have the `teacher` role and own that course. The response includes the saved document ID and extraction counts. Retrieve the extracted page text with `GET /api/v1/documents/{document_id}/text`; the course teacher and enrolled students can read it.

Uploads are limited to 20 MB and 300 pages by default. A request-body limit includes 64 KiB for multipart overhead, so oversized requests are rejected before the endpoint reads the PDF for processing. Configure `RAG_MAX_PDF_SIZE_MB`, `RAG_MAX_PDF_PAGES`, `RAG_MAX_UPLOAD_OVERHEAD_BYTES`, and `RAG_UPLOAD_DIR` to change those limits or the storage folder. Text extraction uses PyMuPDF and preserves page numbers. Scanned PDFs without selectable text are rejected with an explanatory error; OCR is not included yet. Extracted text is currently stored as one page-sized record per non-empty page. A later chunking step can split it into retrieval-sized passages.

There is not yet an API for creating courses or provisioning teacher accounts: registration currently creates student accounts. Until those endpoints are added, uploads require a teacher account and course to already exist in SQLite.

### Frontend

```powershell
cd frontend
npm install
npm run dev
```

The frontend currently renders a minimal placeholder.

## Local data

Runtime database files, uploaded PDFs, and ChromaDB data belong under `database/` in development. These files are ignored by Git. Back them up separately if you need to preserve local data.

## Development status

The backend includes SQLite persistence, registration and bearer-token authentication, a health endpoint, teacher-scoped PDF upload, and page-level text extraction. Course management, OCR, semantic chunking, retrieval, quizzes, and dashboards remain to be implemented.
