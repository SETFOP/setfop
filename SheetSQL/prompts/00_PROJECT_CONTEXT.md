
# SheetSQL by SETFOP — Shared Project Context

You are contributing to SheetSQL V1.

## Product
SheetSQL is a single-owner, local-first spreadsheet-to-SQL workbench.

Users upload Excel, XLS and ODS workbooks or CSV files. Worksheets become SQL tables. Users can query and modify data, inspect activity, reset to the original imported baseline, and export modified workbooks.

## Frozen specifications
The following files are authoritative:
- `ARCHITECTURE.md`
- `API_CONTRACT.md`

Follow them exactly. Do not silently change endpoints, data models, security rules, dependencies, file ownership, or architectural decisions.

If you identify a contradiction:
1. Explain the exact conflict.
2. Cite the relevant sections.
3. Propose the smallest correction.
4. Wait for approval before changing the contract.

## Technology
- Frontend: HTML, CSS, vanilla JavaScript, ES modules.
- Backend: Python 3.12+, FastAPI, Uvicorn.
- Database: SQLite.
- Spreadsheet reading: python-calamine and Python csv.
- XLSX writing: XlsxWriter.
- Deployment: GitHub Pages for static UI; local FastAPI engine on WSL Ubuntu.
- No frontend framework or build system.

## Important boundaries
- All project files must remain under `SheetSQL/`.
- Never modify root website files or root GitHub Pages configuration without explicit approval.
- Never expose the engine to the LAN or internet.
- Never commit secrets, real spreadsheets, or runtime data.
- Do not invent API endpoints.
- Do not add dependencies without justification and a DECISIONS entry.
- Use synthetic test data.
- Keep functions small and responsibilities separated.
- Provide complete files, not disconnected code snippets, when asked to implement.

## Development rules
- Follow the module responsibilities in ARCHITECTURE.md.
- Follow the request and response shapes in API_CONTRACT.md.
- Add tests for implemented behavior.
- Report all assumptions and unverified behavior.
- Never claim a test passed unless it was actually executed.

## Your assignment
Your role and exact task will be provided separately. Work only within that assignment. Do not independently expand the product scope.
