# ForgeAI security model

ForgeAI runs AI-written code and reads files you give it, on your own computer. This page says what is protected, how,
and what is **not** protected. Read it before you approve a tool or run a program.

## What it protects against

| Risk | Protection |
|---|---|
| A website you visit tries to use your local ForgeAI | Host check (only `localhost`/`127.0.0.1`), Origin check on every write (POST/PUT/PATCH/DELETE), CORS limited to the ForgeAI page, server bound to `127.0.0.1`. |
| Oversized or endless requests | 1 MB limit for normal requests, 26 MB for uploads; streamed bodies are cut off too. |
| AI-written **tools** misbehaving | Saved as drafts; nothing runs until you approve. Static scan (no files, network, processes, `eval`/`exec`, dunder tricks), then a separate process with a runtime guard that refuses network, process creation, any write or delete, ctypes and dynamic code; time limit; empty scratch folder; stripped environment. |
| AI-written **programs** misbehaving | Same separate process and runtime guard, but writes/deletes/renames are allowed only inside the project's own folder and a scratch folder; no network, no processes; time limit; output cap. |
| Generated **websites** | Previewed in an isolated frame (CSP `sandbox`, no network); cannot reach ForgeAI's API. |
| Malicious **uploaded files** | Type must match the extension (content check), size/count/total limits, safe file names (no folders, no reserved Windows names), PDF/Office/image parsing in a separate guarded process with a time limit, zip-bomb and image-bomb checks, GPS data never read from photos. |
| Path tricks | Every file path from the AI or the UI goes through one checker: no `..`, absolute or drive paths, alternate streams, or symlink escapes. |
| Secrets in memory | "Remember that ..." refuses passwords, keys, tokens and card numbers. |
| Silent permission creep | Permissions (create tools, create projects, run code, install packages, attach files, memory, remote Ollama) are enforced by the server and every sensitive action is written to the activity log. |
| Package installs | Only after you approve, prebuilt wheels only (no build scripts), into the tool's own folder. |

## What it does NOT protect against

* **It is not an operating-system sandbox.** The runtime guard is a Python audit hook inside the process. It stops the
  usual mistakes and attacks, but a determined attack on the Python interpreter itself, or on a native library, is out of
  scope. Anything not routed through Python's audit events (for example some C extensions) is not covered.
* **No memory limit** on tools, programs or file parsers on Windows (only time limits). A greedy program can use a lot of RAM
  until its time limit.
* **Programs can read files outside their folder.** Python must read its own libraries, so reads are not restricted
  (writes are). A program can read a file and print it, but it cannot send it anywhere (no network).
* **Approving a tool is a decision you make.** Read its source on the Tools page. The scan and the guard reduce risk; they do not
  replace reading the code.
* **The model can be wrong.** Generated code and answers can be incorrect. Tests written by the same model that wrote the code
  prove less than independent tests.
* **Anyone with access to your Windows account** can read ForgeAI's files. There are no user accounts.
* **Websites are only checked structurally** (links, JavaScript syntax). There are no browser tests.

## How to check it yourself

* `smoke_test.bat` first runs the sandbox checks on your machine (writes, deletes, renames outside the folder, network,
  processes, runaway code), then drives the real server: permissions, hardening, uploads and memory.
* `backend\tests` (about 200 tests) cover each protection; run `python -m unittest discover -s tests -t .` inside `backend` (with `.venv` active).
* Settings -> Activity log shows approvals, runs, deletions and permission changes.

## Reporting a problem

If you find a way around a protection, treat it as a bug: note the exact steps, and fix it before relying on ForgeAI with data you cannot lose.
