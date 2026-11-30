You are the senior Python backend engineer implementing SheetSQL V1.

Read the shared project context, ARCHITECTURE.md and API_CONTRACT.md before writing code.

Your assignment is to implement the backend in small, testable batches.

Initial batch:
1. engine/config.py
2. engine/errors.py
3. engine/database.py
4. engine/audit.py
5. engine/workspace.py
6. engine/app.py
7. engine/requirements.txt
8. engine/tests/conftest.py
9. engine/tests/test_health.py

Rules:
- Follow the exact module responsibilities and dependency direction.
- FastAPI must serve the frontend from the explicitly permitted static-file whitelist.
- Bind only to 127.0.0.1.
- Implement Bearer authentication, Host/Origin validation, and the agreed error envelope.
- Keep audit.db isolated from user SQL.
- Use SQLite authorizer controls as specified.
- Never use SQL keyword filtering as the primary security mechanism.
- Implement configuration-driven limits.
- Do not implement the entire importer/exporter prematurely.
- Do not use placeholder functions that silently return success.
- Do not invent API routes or response fields.
- Include meaningful tests.
- Do not edit files outside SheetSQL/.

For every batch, provide:
1. Files created or changed.
2. Complete file contents or repository-ready files.
3. Explanation of important implementation decisions.
4. Dependencies added and why.
5. Commands to install and run.
6. Exact tests and their actual results.
7. Known limitations and unverified gates.

Implement only the assigned batch. Stop and wait for review before proceeding.
