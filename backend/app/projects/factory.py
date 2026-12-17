"""Project factory: request -> plan -> files (one coherent pass) -> checks -> tests -> repair -> saved project.

Yields (step, status, summary, detail, args) updates for the activity card. Files are written only inside a brand-new
folder under <workspace>/projects/. Python code runs only in the guarded runner. Stdlib only; the model is injected.
"""
from __future__ import annotations
import asyncio
import json
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from ..services.base import ProviderError
from ..toolkit.factory import FactoryOutcome
from .spec import KIND_EXT, MAX_FILE_CHARS, MAX_TOTAL_CHARS, PLAN_SCHEMA, ParsedFiles, ProjectPlan, ext_of, parse_file_blocks, validate_plan
from .store import MAX_TRACKED, ProjectStore
from .testing import evaluate_project

STEP_TITLES = ["Plan the project", "Write the files", "Check the code", "Run the tests", "Save and track the project"]
MODIFY_STEP_TITLES = ["Read the project", "Write the changes", "Check the code", "Run the tests", "Save the changes"]
SHOW_BUDGET = 10_000          # characters of project files shown to the model
Update = tuple[int, str, str, str, Optional[dict]]

PLAN_SYSTEM = """You are the planning module of ForgeAI's project generator. Reply with JSON only.
Plan a SMALL project that fully satisfies the request. Choose a kind:
- "web": a static website made of plain HTML, CSS and JavaScript (no npm, no frameworks, no build step). Files: index.html is required; add style.css and script.js (or similar) as needed.
- "python": a program using only the Python standard library. Files: main.py (the program) and test_main.py (unittest tests), both in the project root.
If the user asked for a framework such as React, Vue or Node, choose "web" and build it with plain JavaScript.
Rules: 2 to 6 files; name is lowercase-with-hyphens; every file has a one-line purpose.
Example: {"name":"todo-list","description":"A to-do list web app.","kind":"web","files":[{"path":"index.html","purpose":"page structure"},{"path":"style.css","purpose":"styles"},{"path":"script.js","purpose":"app logic"}]}"""

WRITE_SYSTEM = """You are ForgeAI's project generator. Write EVERY file of the project below, complete and consistent with each other.
Output ONLY files, each in exactly this format, and nothing else (no explanations):
=== FILE: <path> ===
<complete file content>
=== END ===
Rules:
- Create exactly the planned files, with exactly the given paths.
- web: plain HTML, CSS and JavaScript only. No external URLs, CDNs, fonts or images (network is blocked); use CSS and inline SVG instead. Link files with relative paths and make sure every id, class and function used across files matches. Make it look polished: responsive layout, clean modern styling, tasteful CSS transitions and animations where they fit.
- python: standard library only. Put the program in the planned module(s). Write unit tests with unittest in test_*.py in the project root that import the module by file name (for example: from main import add) and cover the main behaviour. The program must not use the network or subprocesses, must not read input() at import time, and must guard its entry point with if __name__ == "__main__".
- Never leave placeholders such as TODO or "rest of code here"."""

MODIFY_SYSTEM = """You are ForgeAI's project editor. You are given a project's current files and a change request.
Make the requested change and keep everything else working. Output ONLY the files that must change or be added, each COMPLETE
(never a fragment or a diff), in exactly this format, and nothing else (no explanations):
=== FILE: <path> ===
<complete file content>
=== END ===
Rules:
- Change only what the request needs. Keep existing features, ids, class names and function names that other files use.
- Only edit files shown below. You may add new files when needed (same kind of project, same folder rules).
- web: plain HTML, CSS and JavaScript only. No external URLs, CDNs, fonts or images (network is blocked).
- python: standard library only. If you change behaviour, update the unit tests in test_*.py so they still pass.
- Never leave placeholders such as TODO or "rest of code here"."""


def _plan_user(request: str, errors: list[str]) -> str:
    return request[:2000] + ("\n\nYour previous plan was rejected:\n- " + "\n- ".join(errors[:6]) if errors else "")


def _file_listing(plan: ProjectPlan) -> str:
    return "\n".join(f"- {f['path']}: {f['purpose']}" for f in plan.files)


class ProjectFactory:
    def __init__(self, provider: Any, model: str, store: ProjectStore, *, options: dict | None = None,
                 gen_timeout: float = 900, test_timeout: float = 60, max_repairs: int = 2, gen_ctx: int = 8192):
        self.provider, self.model, self.store = provider, model, store
        self.options = {**(options or {}), "num_ctx": gen_ctx}   # room for the files in the prompt and in the answer
        self.gen_timeout, self.test_timeout, self.max_repairs = gen_timeout, test_timeout, max_repairs

    # ---- model calls
    async def _plan(self, request: str, errors: list[str]) -> Any:
        msgs = [{"role": "system", "content": PLAN_SYSTEM}, {"role": "user", "content": _plan_user(request, errors)}]
        return await asyncio.wait_for(
            self.provider.complete_json(self.model, msgs, PLAN_SCHEMA, **{"num_predict": 700, **self.options}), 300)

    async def _stream_files(self, messages: list[dict], expected: int) -> AsyncIterator[tuple[str, Any]]:
        """Yields ("progress", files_finished) while the model writes, then ("result", ParsedFiles)."""
        text, done = "", 0
        async with asyncio.timeout(self.gen_timeout):
            async for piece in self.provider.stream_plain(self.model, messages, **{"num_predict": 4000, **self.options}):
                text += piece
                finished = text.count("=== END ===")
                if finished > done:
                    done = finished
                    yield "progress", done
        yield "result", parse_file_blocks(text)

    def _write_messages(self, request: str, plan: ProjectPlan) -> list[dict]:
        user = (f"Project: {plan.name}\nDescription: {plan.description}\nKind: {plan.kind}\nPlanned files:\n{_file_listing(plan)}\n\n"
                f"Original request: {request[:1500]}")
        return [{"role": "system", "content": WRITE_SYSTEM}, {"role": "user", "content": user}]

    def _repair_messages(self, request: str, plan: ProjectPlan, project_dir: Path, problems: list[str]) -> list[dict]:
        report = "\n".join(f"- {p}" for p in problems[:8])[:3500]
        mentioned = [p for p in plan.paths if any(p in x for x in problems)]
        order = mentioned + [p for p in plan.paths if p not in mentioned]
        budget, parts = 11000, []
        for p in order:
            f = project_dir / p
            body = f.read_text(encoding="utf-8", errors="replace") if f.is_file() else "(missing)"
            body = body[:budget]
            budget -= len(body)
            parts.append(f"=== FILE: {p} ===\n{body}\n=== END ===")
            if budget <= 0:
                break
        user = (f"Project: {plan.name}\nDescription: {plan.description}\nKind: {plan.kind}\nOriginal request: {request[:800]}\n\n"
                f"Current files:\n" + "\n".join(parts) + f"\n\nProblems found:\n{report}\n\n"
                "Fix the problems. Output ONLY the files that must change, each COMPLETE, in the same === FILE === format.")
        return [{"role": "system", "content": WRITE_SYSTEM}, {"role": "user", "content": user}]

    # ---- the run
    async def run(self, request: str, outcome: FactoryOutcome) -> AsyncIterator[Update]:
        yield 1, "running", "Planning the project…", "", None
        plan: Optional[ProjectPlan] = None
        errors: list[str] = []
        for _ in range(2):
            try:
                raw = await self._plan(request, errors)
                plan, errors = validate_plan(json.loads(raw))
            except asyncio.TimeoutError:
                errors = ["The model took too long to plan"]
                break
            except ProviderError as e:
                errors = [str(e)]
                break
            except (json.JSONDecodeError, TypeError):
                errors = ["The plan was not valid JSON"]
                plan = None
            if plan:
                break
        if plan is None:
            yield 1, "failed", errors[0][:200] if errors else "No usable plan", "\n".join(errors), None
            for i in range(2, 6):
                yield i, "skipped", "", "", None
            outcome.ok, outcome.summary_for_model = False, "Project creation FAILED while planning; nothing was created. Problems: " + "; ".join(errors[:4])
            return
        name = self.store.unique_name(plan.name)
        yield 1, "done", f"{name} · {plan.kind} · {len(plan.files)} files", plan.description + "\n" + _file_listing(plan), None
        self.store.create(name, description=plan.description, kind=plan.kind, request=request, model=self.model, files=plan.files)
        pdir = self.store.project_dir(name)
        outcome.name = name
        wanted = set(plan.paths)

        problems: list[str] = []
        failing_step = 2
        evaluation: Optional[dict] = None
        last_eval: Optional[dict] = None   # most recent check/test result of THIS attempt, kept for the history
        written: set[str] = set()
        for attempt in range(self.max_repairs + 1):
            outcome.repairs = attempt
            evaluation = last_eval = None
            msgs = self._write_messages(request, plan) if attempt == 0 else self._repair_messages(request, plan, pdir, problems)
            label = "Writing the files" if attempt == 0 else f"Repair attempt {attempt}"
            yield 2, "running", f"{label} (this can take several minutes on a CPU)…", "", None
            parsed: Optional[ParsedFiles] = None
            try:
                async for kind, val in self._stream_files(msgs, len(wanted)):
                    if kind == "progress":
                        yield 2, "running", f"{label}: {val} file(s) written…", "", None
                    else:
                        parsed = val
            except TimeoutError:
                problems, failing_step = [f"The model took longer than {self.gen_timeout:g}s to write the files"], 2
                break
            except ProviderError as e:
                problems, failing_step = [str(e)], 2
                break
            assert parsed is not None
            total = 0
            for path, content in parsed.files.items():
                if path not in wanted or not content.strip():
                    continue
                if len(content) > MAX_FILE_CHARS or total + len(content) > MAX_TOTAL_CHARS:
                    continue
                total += len(content)
                self.store.write_file(name, path, content, overwrite=(path in written))
                written.add(path)
            missing = sorted(wanted - written)
            if parsed.incomplete or missing:
                cut = f" ('{parsed.incomplete}' was cut off)" if parsed.incomplete else ""
                problems, failing_step = [f"These planned files were not written: {', '.join(missing)}{cut}. Write them completely."], 2
                yield 2, "running", f"Attempt {attempt + 1}: {len(missing)} file(s) missing; retrying…", "\n".join(problems), None
                continue
            yield 2, "done", f"{len(written)} file(s) written", ", ".join(sorted(written)), None

            yield 3, "running", "Checking the code…", "", None
            evaluation = await asyncio.to_thread(evaluate_project, pdir, plan.kind, sorted(wanted), timeout=self.test_timeout)
            last_eval = evaluation
            problems = evaluation["problems"]
            checks_failed = [c for c in evaluation["checks"] if not c["ok"]]
            if checks_failed:
                failing_step = 3
                yield 3, "running", f"Attempt {attempt + 1}: {checks_failed[0]['name']}; repairing…", "\n".join(problems), None
                continue
            warns = [c for c in evaluation["checks"] if c["warn"]]
            yield 3, "done", "No problems found" + (f", {len(warns)} warning(s)" if warns else ""), "\n".join(f"{c['name']}: {c['detail']}" for c in warns), None
            if plan.kind == "web":
                yield 4, "skipped", "No automated tests for web pages yet; open the preview to try it", "", None
                break
            t = evaluation["tests"]
            if evaluation["ok"]:
                yield 4, "done", f"{t['count']} test(s) passed" + (f" after {attempt} repair(s)" if attempt else ""), t["output"][-1500:], None
                break
            failing_step = 4
            yield 4, "running", f"Attempt {attempt + 1}: tests failed; repairing…", "\n".join(problems), None

        passed = bool(last_eval and last_eval["ok"])
        if not written:   # nothing usable was ever written: remove the empty shell
            self.store.delete(name)
            outcome.name = None
            yield 2, "failed", (problems[0] if problems else "The model wrote no files")[:200], "\n".join(problems), None
            for i in range(3, 6):
                yield i, "skipped", "", "", None
            outcome.ok, outcome.summary_for_model = False, "Project creation FAILED; the model produced no usable files and nothing was kept. Problems: " + "; ".join(problems[:4])
            return
        if not passed:
            yield failing_step, "failed", (problems[0] if problems else "unknown problem")[:200], "\n".join(problems), None
            for i in range(failing_step + 1, 5):
                yield i, "skipped", "", "", None

        self.store.update(name, repairs=outcome.repairs)
        m = self.store.refresh_files(name)
        self.store.update(name, entry=plan.entry, status="passing" if passed else "failing", last_checked=self.store.now())
        self.store.add_history(name, {"kind": "create", "ok": passed, "summary": f"{len(m['files'])} files, {outcome.repairs} repair(s)" + ("" if passed else ", still failing"),
                                      "details": {"request": request[:500], "model": self.model, "problems": problems[:6]}})
        if last_eval:
            self.store.add_history(name, {"kind": "test", "ok": passed, "summary": "all checks passed" if passed else "; ".join(problems)[:200],
                                          "details": {"checks": last_eval["checks"], "tests": last_eval["tests"]}})
        yield 5, "done", f"Saved '{name}' ({len(m['files'])} files)" + ("" if passed else " with problems"), f"Folder: projects/{name}", {"project": name}
        outcome.ok = passed
        listing = ", ".join(f["path"] for f in m["files"])
        how = "Open the preview in the Projects page." if plan.kind == "web" else "Run it from the Projects page."
        outcome.summary_for_model = (
            f"Created project '{name}' ({plan.kind}): {plan.description} Files: {listing}. "
            + ("All checks passed" + (f" (after {outcome.repairs} automatic repair(s))" if outcome.repairs else "") + ". " + how if passed
               else f"It still has problems after {outcome.repairs} repair attempt(s): {'; '.join(problems[:3])[:500]}. Be upfront that it does not fully work yet and the user can inspect it in Projects. ")
            + (" Web pages were only checked structurally (no browser tests)." if plan.kind == "web" else ""))

    # ---- modify an existing project
    @staticmethod
    def _order_for_request(paths: list[str], request: str, entry: str) -> list[str]:
        low = request.lower()
        def rank(p: str) -> tuple:
            base = p.rsplit("/", 1)[-1].lower()
            return (0 if base in low or p.lower() in low else 1, 0 if p == entry or p in ("index.html", "main.py") else 1, p)
        return sorted(paths, key=rank)

    def _modify_messages(self, m: dict, request: str, shown: dict[str, str], hidden: list[str]) -> list[dict]:
        parts = [f"=== FILE: {p} ===\n{c}\n=== END ===" for p, c in shown.items()]
        note = (f"\nThese files exist but are too large to show, so do NOT change them: {', '.join(hidden)}\n" if hidden else "")
        user = (f"Project: {m['name']}\nKind: {m['kind']}\nDescription: {m.get('description', '')}\n\nCurrent files:\n" + "\n".join(parts) + note
                + f"\n\nChange request: {request[:1500]}")
        return [{"role": "system", "content": MODIFY_SYSTEM}, {"role": "user", "content": user}]

    async def modify(self, name: str, request: str, outcome: FactoryOutcome) -> AsyncIterator[Update]:
        """Change an existing project: read it, let the model rewrite the files that must change, check and test the
        result, repair if needed. The previous version is always kept; if a project that was passing ends up failing, the
        change is rolled back so the user never loses a working project."""
        def fail_all(msg: str, detail: str = "") -> list[Update]:
            outcome.ok, outcome.summary_for_model = False, msg
            return [(i, "skipped", "", "", None) for i in range(2, 6)]

        yield 1, "running", "Reading the project…", "", None
        try:
            m = self.store.refresh_files(name)
            pdir = self.store.project_dir(name)
        except (OSError, ValueError, KeyError):
            yield 1, "failed", f"Project '{name}' was not found", "", None
            for u in fail_all(f"Project change FAILED: project '{name}' was not found; nothing was changed."):
                yield u
            return
        kind = m["kind"]
        existing = [f["path"] for f in m["files"]]
        shown: dict[str, str] = {}
        hidden: list[str] = []
        budget = SHOW_BUDGET
        for path in self._order_for_request(existing, request, m.get("entry") or ""):
            try:
                text, truncated = self.store.read_file(name, path)
            except (OSError, ValueError):
                continue    # binary or unreadable: never shown, never changed
            if truncated or len(text) > budget:
                hidden.append(path)
                continue
            shown[path] = text
            budget -= len(text)
        if not shown:
            yield 1, "failed", "The project's files are too large or unreadable to edit", ", ".join(hidden), None
            for u in fail_all("Project change FAILED: the project's files are too large to edit here; nothing was changed."):
                yield u
            return
        yield 1, "done", f"{len(shown)} file(s) read" + (f", {len(hidden)} too large to edit" if hidden else ""), ", ".join(shown), {"project": name}

        plan = ProjectPlan(name, m.get("description", ""), kind, [{"path": p, "purpose": ""} for p in existing])
        was_passing = m.get("status") == "passing"
        backup_id = self.store.backup_files(name, existing)
        added: list[str] = []
        changed: list[str] = []
        problems: list[str] = []
        failing_step = 2
        last_eval: Optional[dict] = None
        total = 0
        for attempt in range(self.max_repairs + 1):
            outcome.repairs = attempt
            last_eval = None
            msgs = (self._modify_messages(m, request, shown, hidden) if attempt == 0
                    else self._repair_messages(request, ProjectPlan(name, plan.description, kind, [{"path": p, "purpose": ""} for p in sorted({*existing, *added})]), pdir, problems))
            label = "Writing the changes" if attempt == 0 else f"Repair attempt {attempt}"
            yield 2, "running", f"{label} (this can take several minutes on a CPU)…", "", None
            parsed: Optional[ParsedFiles] = None
            try:
                async for k, val in self._stream_files(msgs, 1):
                    if k == "progress":
                        yield 2, "running", f"{label}: {val} file(s) written…", "", None
                    else:
                        parsed = val
            except TimeoutError:
                problems, failing_step = [f"The model took longer than {self.gen_timeout:g}s to write the changes"], 2
                break
            except ProviderError as e:
                problems, failing_step = [str(e)], 2
                break
            assert parsed is not None
            wrote: list[str] = []
            for path, content in parsed.files.items():
                exists = (pdir / path).is_file()
                if exists and attempt == 0 and path not in shown:
                    continue                                  # only files the model was shown in full may be replaced
                if not exists and not (ext_of(path) in KIND_EXT[kind] and (kind == "web" or "/" not in path)
                                       and len(existing) + len(added) < MAX_TRACKED):
                    continue
                if not content.strip() or len(content) > MAX_FILE_CHARS or total + len(content) > MAX_TOTAL_CHARS:
                    continue
                total += len(content)
                self.store.write_file(name, path, content, overwrite=True)
                wrote.append(path)
                if not exists and path not in added:
                    added.append(path)
                elif exists and path not in changed:
                    changed.append(path)
            if not wrote:
                cut = f" ('{parsed.incomplete}' was cut off; change less at once)" if parsed.incomplete else ""
                problems, failing_step = [f"No usable file changes were returned{cut}. Return the complete changed files."], 2
                yield 2, "running", f"Attempt {attempt + 1}: no usable changes; retrying…", "\n".join(problems), None
                continue
            yield 2, "done", f"{len(changed) + len(added)} file(s) changed", ", ".join(changed + added), None

            yield 3, "running", "Checking the code…", "", None
            paths_now = [f["path"] for f in self.store.refresh_files(name)["files"]]
            last_eval = await asyncio.to_thread(evaluate_project, pdir, kind, sorted(paths_now), timeout=self.test_timeout)
            problems = last_eval["problems"]
            bad = [c for c in last_eval["checks"] if not c["ok"]]
            if bad:
                failing_step = 3
                yield 3, "running", f"Attempt {attempt + 1}: {bad[0]['name']}; repairing…", "\n".join(problems), None
                continue
            warns = [c for c in last_eval["checks"] if c["warn"]]
            yield 3, "done", "No problems found" + (f", {len(warns)} warning(s)" if warns else ""), "\n".join(f"{c['name']}: {c['detail']}" for c in warns), None
            if kind == "web":
                yield 4, "skipped", "No automated tests for web pages yet; open the preview to try it", "", None
                break
            t = last_eval["tests"]
            if last_eval["ok"]:
                yield 4, "done", f"{t['count']} test(s) passed" + (f" after {attempt} repair(s)" if attempt else ""), t["output"][-1500:], None
                break
            failing_step = 4
            yield 4, "running", f"Attempt {attempt + 1}: tests failed; repairing…", "\n".join(problems), None

        passed = bool(last_eval and last_eval["ok"])
        touched = changed + added
        if not touched:    # nothing was ever applied
            yield 2, "failed", (problems[0] if problems else "The model returned no changes")[:200], "\n".join(problems), None
            for i in range(3, 6):
                yield i, "skipped", "", "", None
            outcome.ok, outcome.summary_for_model = False, "Project change FAILED; the model returned no usable changes and the project is unchanged. Problems: " + "; ".join(problems[:3])
            return
        rolled_back = False
        if not passed:
            yield failing_step, "failed", (problems[0] if problems else "unknown problem")[:200], "\n".join(problems), None
            for i in range(failing_step + 1, 5):
                yield i, "skipped", "", "", None
            if was_passing:      # never trade a working project for a broken one
                self.store.restore_backup(name, backup_id, added)
                rolled_back = True
        m2 = self.store.refresh_files(name)
        self.store.update(name, repairs=outcome.repairs, updated_at=self.store.now(), last_checked=self.store.now(),
                          status="passing" if (passed or rolled_back) else "failing")
        self.store.add_history(name, {"kind": "modify", "ok": passed, "summary": ("rolled back: " if rolled_back else "") + (", ".join(touched))[:160],
                                      "details": {"request": request[:500], "model": self.model, "backup": backup_id, "changed": changed, "added": added,
                                                  "rolled_back": rolled_back, "problems": problems[:6]}})
        if rolled_back:
            yield 5, "done", f"Change did not work, so '{name}' was restored to its previous version", f"Folder: projects/{name}", {"project": name}
            outcome.ok = False
            outcome.summary_for_model = (f"The requested change to project '{name}' did NOT work after {outcome.repairs} repair attempt(s) and was undone: the project is back "
                                         f"to its previous working version. Problems: {'; '.join(problems[:3])[:500]}. Tell the user plainly, and suggest a smaller or more specific change.")
            return
        yield 5, "done", f"Saved changes to '{name}' ({len(touched)} file(s))" + ("" if passed else " with problems"), f"Folder: projects/{name}", {"project": name}
        outcome.ok, outcome.name = passed, name
        how = "Open the preview in the Projects page." if kind == "web" else "Run it from the Projects page."
        outcome.summary_for_model = (
            f"Modified project '{name}'. Changed files: {', '.join(changed) or 'none'}. New files: {', '.join(added) or 'none'}. "
            + (("All checks passed" + (f" (after {outcome.repairs} automatic repair(s))" if outcome.repairs else "") + ". " + how) if passed
               else f"It still has problems after {outcome.repairs} repair attempt(s): {'; '.join(problems[:3])[:500]}. Be upfront that it does not fully work yet; the previous version is kept in the project's backups.")
            + (" Web pages were only checked structurally (no browser tests)." if kind == "web" else ""))
