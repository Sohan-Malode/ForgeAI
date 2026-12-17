<p align="center">
  <img src="frontend/public/brand/forgeai-logo.png" alt="ForgeAI logo" width="220">
</p>

<h1 align="center">ForgeAI</h1>

<h3 align="center">Your Local AI Workspace Assistant</h3>

<p align="center"><strong>An AI-powered workspace assistant and tool creation engine.</strong> Connect a local language model to your development workspace to generate Python tools, inspect code, execute programs, and manage file changes through an approval-based workflow.</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=61DAFB" alt="React">
  <img src="https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white" alt="TypeScript">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Ollama-111111?style=for-the-badge&logo=ollama&logoColor=white" alt="Ollama">
  <img src="https://img.shields.io/badge/SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white" alt="SQLite">
  <img src="https://img.shields.io/badge/License-MIT-2E7D32?style=for-the-badge" alt="MIT License">
</p>

---

## Table of Contents

- [Overview](#overview)
- [Problem Statement](#problem-statement)
- [Solution and Approach](#solution-and-approach)
- [Key Features](#key-features)
  - [Chat and Models](#chat-and-models)
  - [ToolFactory](#toolfactory)
  - [Projects and Workspace](#projects-and-workspace)
  - [File Attachments](#file-attachments)
- [Tech Stack](#tech-stack)
- [System Architecture](#system-architecture)
- [Project Flow](#project-flow)
- [How ForgeAI Works](#how-forgeai-works)
- [Workspace and Approval Workflow](#workspace-and-approval-workflow)
- [File Structure](#file-structure)
- [Getting Started](#getting-started)
  - [Prerequisites](#prerequisites)
  - [Recommended Windows Installation](#recommended-windows-installation)
  - [Developer Setup](#developer-setup)
- [Configuration](#configuration)
- [AI Models and Ollama Setup](#ai-models-and-ollama-setup)
- [Usage Guide](#usage-guide)
- [Security Model and Limitations](#security-model-and-limitations)
- [Testing](#testing)
  - [Run Tests and Checks](#run-tests-and-checks)
  - [Recorded Verification](#recorded-verification)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)
- [About the Developer](#about-the-developer)

![ForgeAI main chat interface with model selection and local service status](docs/images/Main%20Chat%20Interface.png)

*The home screen brings chat, model selection, and local service status together.*

## Overview

ForgeAI is a local-first AI workspace assistant and tool creation engine. It connects a development workspace to a language model served by Ollama and provides a place to generate Python tools, inspect code, manage projects, and review workspace changes. ForgeAI runs its backend locally by default, with the API bound to `127.0.0.1` and Ollama at `http://127.0.0.1:11434`.

## Problem Statement

AI-generated code can be difficult to inspect and manage when it is separated from the files and workflows a developer already uses. A generated file or tool also should not be treated as ready merely because a model produced it. Developers need to inspect proposed changes, see verification results, and decide whether to apply a file change, install a dependency, or run code.

ForgeAI addresses these workflow needs by bringing local chat, project and workspace views, generated tool review, and explicit approval steps into one application.

## Solution and Approach

ForgeAI uses a React and TypeScript interface with a Python FastAPI backend. The backend communicates with an Ollama server through its HTTP API, stores application metadata and conversation history in SQLite, and manages project and workspace operations.

For sensitive operations, ForgeAI separates generation or proposal creation from approval and execution. Tool source is validated and checked before it can become a draft; package installation and tool execution have separate approval steps. Workspace file changes and Python execution are presented as pending proposals that require explicit approval. These controls are application-level safeguards and do not create an operating-system security boundary.

## Key Features

### Chat and Models

- Stream chat conversations and retain conversation history in SQLite.
- Discover and select models available through the configured Ollama server.
- Configure the Ollama address, model, context window, and application permissions in Settings.
- Reattach to background runs and cancel active work.
- Save user-requested memory notes and review activity in the audit log.

### ToolFactory

- Generate Python tools from chat requests and review their source in generation activity and the Tools page.
- Validate tool specifications and Python signatures, run static checks, generate tests, and add independent contract and edge checks.
- Attempt repairs using test failure details, then rerun verification.
- Review test outcomes, tool history, and requested packages.
- Require explicit approval before third-party package installation. Package approval and tool approval are separate.
- Keep package-dependent tools as non-runnable verification candidates until required tests pass. Passing candidates become drafts; drafts still require separate approval before execution.
- Enable, disable, test, run, or delete approved tools.

![Custom calculator tool run form with typed inputs and result](docs/images/Custom%20calculator%20tool.png)

*Approved tools expose their declared arguments in a typed run form and show the result.*

Package installation uses prebuilt wheels in a tool-specific dependency directory. That directory is not an operating-system security boundary. Package requests without pinned versions may resolve to a compatible version at installation time.

### Projects and Workspace

- Generate static web projects using HTML, CSS, and JavaScript, or Python projects using the standard library.
- Review project files, checks, test results, repair attempts, and history.
- Run Python projects, preview web projects, and download project archives.
- Browse workspace files with read-only list, read, and search tools.
- Review proposed workspace file creation or replacement before applying it.
- Review Python execution proposals for workspace scripts; execution requires configured permissions and explicit approval.

### File Attachments

- Attach supported PDF, Word, Excel, CSV, JSON, text/code, and image files to chat.
- Validate file types and apply file size and count limits.
- Extract file content in a separate guarded process.
- Include image content only when the selected model supports vision.

## Tech Stack

| Area | Technologies |
|---|---|
| Frontend | React 18, TypeScript, Vite, Tailwind CSS, Framer Motion, React Markdown, Highlight.js |
| Backend | Python, FastAPI, Uvicorn, Pydantic, SQLAlchemy, HTTPX |
| Database | SQLite through SQLAlchemy |
| Model integration | Ollama HTTP API |
| File processing | `pypdf`, `python-docx`, `openpyxl`, Pillow, and Python standard-library parsers |

Dependency manifests: [`backend/requirements.txt`](backend/requirements.txt), [`frontend/package.json`](frontend/package.json), and [`frontend/package-lock.json`](frontend/package-lock.json).

## System Architecture

~~~mermaid
flowchart LR
    U[User] --> UI[React and TypeScript UI]
    UI -->|HTTP API and streamed events| API[FastAPI backend<br/>127.0.0.1]
    DEV[Vite development server<br/>127.0.0.1:5173] -. proxies /api .-> API
    API --> DB[(SQLite<br/>data/forgeai.db)]
    API --> FS[Local data and workspace files]
    API --> RUN[Separate Python harness processes]
    API -->|Ollama HTTP API| O[Ollama<br/>127.0.0.1:11434 by default]
~~~

The React and TypeScript frontend sends requests to the FastAPI backend. During development, Vite serves the UI and proxies `/api` requests to the backend. In an installed build, FastAPI serves the built frontend. The backend owns settings, permissions, chat, SQLite metadata, uploads, and tool, project, and workspace operations. Project files and uploads live under the workspace; application data and database files live under the data directory.

Generated tools, project code, workspace scripts, and file extraction use separate Python processes with workload-specific harnesses. Those processes have Python-level restrictions; the production application does not currently use an integrated operating-system sandbox.

## Project Flow

~~~mermaid
flowchart TD
    A[User request] --> B[Chat interface]
    B --> C[FastAPI backend and agent orchestration]
    C <--> D[Ollama model]
    C --> E{Requested work}
    E -->|Inspect workspace| F[Read-only list, read, or search]
    E -->|Create or replace a file| G[Pending workspace proposal]
    E -->|Run a workspace script| H[Pending execution proposal]
    E -->|Create a tool| I[Generate, validate, scan, and test]
    E -->|Create a project| J[Generate project files]
    G --> K{User decision}
    K -->|Approve| L[Apply approved change]
    K -->|Reject| M[Reject proposal]
    H --> N{User decision}
    N -->|Approve| O[Run through the current restricted Python runner]
    N -->|Reject| P[Reject execution]
    I --> Q{Required tests pass?}
    Q -->|Yes| R[Save as draft: separate tool approval is still required]
    Q -->|No| S[Report failure or attempt repair]
    F --> T[Return result to chat]
    L --> T
    O --> T
    J --> U[Review, test, preview, or run as applicable]
~~~

The model can help generate content and identify requested work. File changes, package installation, and program execution follow their respective review and approval flows; a model response by itself does not apply a pending file proposal.

## How ForgeAI Works

1. A user interacts with ForgeAI through the chat interface, selects an available model, and submits a request.
2. The backend handles the request, stores conversation data, and coordinates relevant agent or application operations.
3. When model inference is needed, the backend communicates with the configured Ollama server. The model can return conversational text or content used by a supported tool, project, or workspace workflow.
4. ForgeAI validates and verifies generated tools and projects using the applicable checks. Tool test failures can be supplied to repair attempts; verification is rerun after repair.
5. Operations requiring approval remain pending until the user acts through the relevant interface. The backend applies its permission checks when handling sensitive actions.
6. ForgeAI reports results from the underlying operation, including captured output or errors where available.

Workspace Python execution uses a separate child process and a restricted Python-level runner. This is defense-in-depth, not an operating-system sandbox.

![Successful Python execution result](docs/images/Screenshot_06_Successful_Python_Execution.png)

*The activity panel reports a successful run and displays its output.*

![Failed Python execution result with traceback](docs/images/Screenshot_07_Failed_Python_Execution.png)

*Failed runs surface traceback details to help diagnose execution errors.*

## Workspace and Approval Workflow

### Workspace inspection

The workspace tools provide read-only file listing, file reading, and search. Paths are checked by the backend against the configured workspace.

![Workspace explorer showing project and upload folders with proposal panels](docs/images/Workspace%20Explorer.png)

*The workspace menu lists project folders and provides access to workspace-change and execution proposals.*

### File change proposals

Creating a proposal does not itself write a file. A proposal can describe creating a new text file or replacing an existing file. Replacement checks the expected current file hash at approval time; a stale proposal is rejected instead of silently overwriting a changed file. The user can approve or reject a pending proposal in the workspace interface.

![Workspace file creation proposal with approve and reject controls](docs/images/Workspace%20Changes.png)

*A generated workspace file appears as a pending proposal with explicit approve and reject controls.*

### Workspace Python execution

A request to run an existing workspace Python file creates a pending execution proposal. The request is single-use and remains pending until explicit approval or rejection. The required program-run and approved-Python-run permissions must be enabled before execution. Approval launches the script through the current restricted Python runner; it does not mean the program ran inside an OS-enforced sandbox.

![Workspace Python execution approval card](docs/images/Python%20Execution%20Approval.png)

*A workspace Python execution proposal is shown with separate approve-and-run and reject actions.*

### Tool and package approval

Package-dependent tools remain non-runnable verification candidates until the user explicitly approves the package request and the required test suite passes. Successful candidates can be saved as drafts. Tool approval is a separate decision before a draft can be enabled or executed. A proposed package version without an explicit pin may resolve to a compatible version during installation.

## File Structure

~~~text
ForgeAI/
|-- backend/
|   |-- app/
|   |   |-- agent/       # Chat orchestration and agent tools
|   |   |-- api/         # FastAPI routes
|   |   |-- core/        # Configuration, path checks, and request hardening
|   |   |-- db/          # SQLAlchemy models and SQLite setup
|   |   |-- files/       # Upload storage and guarded extraction
|   |   |-- projects/    # Project and workspace operations and runners
|   |   |-- services/    # Ollama, chat, settings, runs, memory, and audit
|   |   `-- toolkit/     # ToolFactory, scanner, tests, and tool storage
|   |-- tests/           # Backend tests
|   `-- requirements.txt
|-- frontend/
|   |-- public/          # Brand assets
|   |-- src/             # React and TypeScript application
|   |-- tests/           # Frontend tests
|   `-- package.json
|-- scripts/             # Windows setup and launch helper
|-- docs/
|   |-- images/          # Application screenshots
|   `-- SECURITY.md      # Security controls and limitations
|-- security_prototypes/ # Experimental, non-integrated sandbox work
|-- Install ForgeAI.bat
|-- Start ForgeAI.bat
`-- smoke_test.bat
~~~

`data/` and `workspace/` are runtime storage directories. They can contain private application data and user files; they are not source-code directories.

## Getting Started

### Prerequisites

- Windows and Python 3.10 or newer.
- Node.js 18 or newer and npm to build the frontend.
- Ollama for model-powered chat and generation. The installer can help install Ollama and download the default model; this step can be skipped.
- `winget` is optional. The installer can use it to obtain missing prerequisites when available.
- Node.js 22.6 or newer is required for the frontend test script, which uses Node's built-in TypeScript stripping.

### Recommended Windows Installation

1. Extract the ForgeAI project or downloaded archive to a folder.
2. Run **`Install ForgeAI.bat`** from that folder.
3. Follow the prompts. The installer creates `backend/.venv`, installs backend and frontend dependencies, builds the UI, initializes local storage, and checks Ollama.
4. To start ForgeAI later, run **`Start ForgeAI.bat`**. Keep its console window open while using the application.

The installer accepts `--model NAME`, `--yes`, `--no-launch`, `--no-browser`, and `--skip-ollama`. For example, to install with a selected model and not launch afterward:

~~~powershell
.\Install ForgeAI.bat --model qwen2.5-coder:7b --no-launch
~~~

The installed application opens at `http://127.0.0.1:8000` by default. The wrappers and setup helper are [`Install ForgeAI.bat`](<Install ForgeAI.bat>), [`Start ForgeAI.bat`](<Start ForgeAI.bat>), and [`scripts/forgeai_setup.py`](scripts/forgeai_setup.py).

### Developer Setup

From the project root, create the backend environment and install the declared dependencies:

~~~powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
~~~

Start the backend in that terminal:

~~~powershell
.\.venv\Scripts\python.exe -m app.main
~~~

In a second terminal, install the locked frontend dependencies and start Vite:

~~~powershell
cd frontend
npm ci
npm run dev
~~~

Open `http://127.0.0.1:5173` for the development UI. Vite proxies API requests to `http://127.0.0.1:8000`. The installed build uses the backend-served UI at `http://127.0.0.1:8000`.

## Configuration

ForgeAI reads the following environment variables when it starts. The application Settings page also lets you change the Ollama address, model, context window, and permissions.

| Variable | Default | Purpose |
|---|---|---|
| `FORGEAI_MODEL` | `qwen2.5-coder:3b` | Default Ollama model |
| `FORGEAI_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama server address |
| `FORGEAI_PORT` | `8000` | Backend port |
| `FORGEAI_CTX` | `4096` | Context-token budget |
| `FORGEAI_DATA` | `<project>/data` | Application data and SQLite database directory |
| `FORGEAI_WORKSPACE` | `<project>/workspace` | Workspace and generated project files |

Remote Ollama access is disabled by default and requires enabling the corresponding permission in Settings. Do not put credentials or private user data in the repository.

## AI Models and Ollama Setup

ForgeAI uses Ollama's HTTP API. Install Ollama from [ollama.com/download](https://ollama.com/download) if it is not already available. With Ollama running, download the default model in PowerShell:

~~~powershell
ollama pull qwen2.5-coder:3b
~~~

The default model is `qwen2.5-coder:3b`. Model availability and performance depend on your Ollama installation and hardware. You can select another installed model in ForgeAI Settings or use the installer's `--model NAME` option. Ollama setup can be skipped with `--skip-ollama`, but chat and generation require a reachable model server.

![Settings page showing Ollama connection and default model configuration](docs/images/Model%20Configuration%20-%20Settings.png)

*Configure the Ollama address, default model, and context window in Settings.*

## Usage Guide

1. Start ForgeAI with `Start ForgeAI.bat`, or use the developer startup commands above.
2. Confirm that the application reports a connection to Ollama.
3. Select an available model and start a conversation.
4. Ask ForgeAI to generate a tool or project. Review the generated source and verification results.
5. If a tool requests third-party packages, inspect the request and approve installation only if you accept it. Package approval does not approve the tool.
6. Review a verified tool draft and approve it separately before enabling or executing it.
7. Review workspace file-change proposals before approving or rejecting them.
8. For workspace Python scripts, review the execution proposal and approve or reject it explicitly. Inspect the reported result after execution.

A pending proposal is not an applied file change, and a generated program is not automatically executed merely because it was discussed in chat.

## Security Model and Limitations

ForgeAI includes application-level validation, permissions, and approval workflows, but generated Python still runs under the current Windows user account.

### Current protections

- ToolFactory validates generated specifications and signatures, applies static source checks, generates tests, and adds independent contract and edge checks before a tool can become a draft.
- Tool, project, workspace, and file-processing workloads use separate Python processes and workload-specific harnesses.
- Python audit hooks, guarded imports, path restrictions, time limits, and output controls provide defense-in-depth for the applicable workloads.
- Package installation requires explicit approval and uses prebuilt wheels in a tool-specific dependency directory.
- Workspace changes and script execution use explicit proposal and approval flows. The backend checks permissions; frontend controls alone are not the security boundary.

### Limitations and experimental work

- Production execution does **not** have an integrated operating-system sandbox. Production does not use AppContainer, Job Objects, Windows Sandbox, or a restricted Windows account.
- Generated Python processes run as the current Windows user. Python audit hooks, import guards, and static scanning are not a complete security boundary; determined code may bypass Python-level checks, especially through native extensions or interpreter/runtime vulnerabilities.
- Python-level filesystem controls do not prove that generated code cannot read files outside its intended working area. Do not run untrusted code with sensitive files or credentials accessible to the Windows account.
- The production runners do not enforce hard CPU or memory quotas. Time and output controls do not provide those quotas.
- **Network isolation is unproven.** Python-level network restrictions and a network timeout do not establish that Windows itself blocked network access.
- Package approval is a user decision, not a guarantee that a package is safe. Dependency directories are not operating-system security boundaries, and unpinned package requests may resolve to a compatible version at installation time.
- ForgeAI should not be treated as a hardened environment for hostile code or untrusted packages.

The separate Windows AppContainer, Job Object, combined-sandbox, and native-launcher prototypes under [`security_prototypes/`](security_prototypes/) are experimental and are **not integrated** into production execution. AppContainer profile creation previously failed with `E_ACCESSDENIED` (`0x80070005`). The latest Stage B.5 test run did not create or resume a sandboxed child. VHDX-backed storage and exact ACL providers remain incomplete, and trusted harness-result validation is outstanding. These prototypes do not establish production OS isolation or network isolation.

See [`docs/SECURITY.md`](docs/SECURITY.md) for additional implementation detail and limitations.

## Testing

### Run Tests and Checks

Run backend tests from `backend` using the project virtual environment:

~~~powershell
cd backend
.\.venv\Scripts\python.exe -m pytest
~~~

Run frontend tests, type checking, and a production build from `frontend`:

~~~powershell
cd frontend
npm test
npm run typecheck
npm run build
~~~

The frontend test script uses Node's built-in TypeScript stripping and requires Node.js 22.6 or newer. The installer requires Node.js 18 or newer to build the UI.

### Recorded Verification

The latest recorded release-readiness checks were:

- Backend focused tests: **35 passed, 1 skipped** across workspace changes, workspace execution, workspace listing, security, and smoke-chat safety tests.
- Frontend tests: **20 passed, 0 failed**.
- Frontend TypeScript typecheck: passed.
- Frontend production build: passed. Vite reported that the JavaScript bundle exceeds its 500 kB warning threshold.
- Backend startup and `/api/health`: passed using isolated temporary data and workspace directories.
- Ollama connectivity: passed; the configured default model was available.
- Backend syntax parsing: all 66 application Python files parsed successfully.
- Dependency consistency check: `pip check` reported no broken requirements.

These checks do not represent full end-to-end release certification. The full backend test suite, installer, live chat workflow, and complete UI workflow were not run as part of this verification. The frontend development server printed its ready banner, but its HTTP response was not verified. Results may vary by environment; rerun the commands above before relying on them.

## Roadmap

This roadmap reflects documented limitations and remains subject to change:

- Continue the security research toward a production-capable OS-enforced execution boundary. The existing native sandbox prototypes are experimental and require successful platform, lifecycle, cleanup, and verification work before production integration.
- Complete trusted harness-result validation and the outstanding filesystem/ACL and VHDX-backed storage work before describing those controls as available.
- Expand end-to-end verification of installation, chat, workspace proposals, and execution workflows.
- Investigate frontend bundle-size optimization; the recorded production build reports a bundle-size warning.

These are future work items, not implemented production capabilities.

## Contributing

Contributions are welcome. A typical contribution workflow is:

1. Fork the repository.
2. Create a feature branch for your change.
3. Make the change and run the relevant checks.
4. Submit a pull request with a clear description of the problem and solution.

Please keep security limitations and test evidence accurate when changing documentation or execution behavior. No automated contribution or review process is implied by these instructions.

## License

ForgeAI is distributed under the [MIT License](LICENSE). Third-party software, assets, and services used by ForgeAI remain subject to their respective licenses and terms.

## About the Developer

**Sohan Malode**

ForgeAI is independently developed and maintained by Sohan Malode.