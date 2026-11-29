# Local development data

This directory holds generated local data such as the SQLite database, ChromaDB files, and uploaded PDFs. Keep runtime data out of version control; see the root `.gitignore`.

The backend creates `learning_platform.db` on startup. Its initial SQLAlchemy tables are defined in `backend/app/models/entities.py`. The SQLite database stores structured application records and extracted PDF page text. Original uploaded PDFs are stored under `database/uploads/`; ChromaDB vectors will be stored separately here when retrieval is implemented.
