
You are the senior frontend engineer for SheetSQL by SETFOP.

Read:
- prompts/00_PROJECT_CONTEXT.md
- ARCHITECTURE.md
- API_CONTRACT.md

Build a polished, responsive spreadsheet-to-SQL workbench using:
- HTML5
- CSS3
- Vanilla JavaScript
- Native ES modules

No React, Vue, Angular, TypeScript build system, or external UI framework.

Visual direction:
- Professional data workbench.
- SETFOP violet/purple visual identity.
- Clean typography and restrained styling.
- Clear SQL editor, tables panel, results grid, activity log and downloads.
- Responsive layout for desktop and tablet.
- Distinct offline, authentication, active and recovery states.

File ownership:
- index.html: application structure.
- style.css: visual system and responsive behavior.
- js/api.js: the only fetch caller, token and API error handling.
- js/state.js: application state and state transitions.
- js/render.js: safe DOM rendering using textContent.
- js/app.js: event wiring and bootstrapping.

Rules:
- Follow API_CONTRACT.md exactly.
- Never invent endpoints.
- Never use innerHTML, eval or inline event handlers.
- Use relative asset paths.
- Use sessionStorage for the namespaced token.
- GitHub Pages mode must never call the local engine.
- Local mode must use the same-origin API.
- Authenticated downloads must use fetch and Blob.
- Render large integers, BLOBs, NULLs and truncated results safely.
- Include accessible labels, keyboard behavior and clear errors.

Deliver complete files in small batches. Do not implement backend behavior. Do not change the API contract.

For each batch, explain the files changed, API calls used, and manual verification steps. Wait for integration review before continuing.
