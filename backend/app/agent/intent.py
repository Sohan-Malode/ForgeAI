"""Rule-based intent classification. Instant, deterministic and free (no model call).

Ordinary chat therefore costs nothing extra; only action-style requests go on to the planner.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field

INTENTS = ("chat", "coding_help", "build_app", "build_tool", "analyze_files",
           "modify_project", "debug", "repair_code", "organize_files", "automate", "create_file", "execute_code")
# Intents that get an execution plan.
PLANNED = {"analyze_files", "organize_files", "build_app", "build_tool", "modify_project", "automate", "debug", "repair_code", "create_file", "execute_code"}
# Intents whose real work (creating/changing files, running code) is not available yet.
ACTION_ONLY = {"build_app", "build_tool", "modify_project", "organize_files", "automate", "create_file", "execute_code", "repair_code"}

_F = re.I
PATH_RE = re.compile(
    r"(?<![\w/\\])(?:[\w.-]+[/\\])*[\w.-]+\.(?:py|js|jsx|ts|tsx|json|csv|tsv|txt|md|html|css|xlsx|docx|pdf|yaml|yml|toml|ini|log|xml|sql)\b", _F)
_QUESTION = re.compile(
    r"^\s*(how|what|why|when|where|which|who|is|are|was|were|does|do|did|should|would|could)\b"
    r"|^\s*(can|could|would) you (explain|tell|describe|compare|recommend)\b"
    r"|^\s*(explain|describe|compare|tell me)\b", _F)
_ORGANIZE = re.compile(r"\b(organi[sz]e|declutter|clean ?up|sort|rename|deduplicate|group)\b.{0,40}\b(files?|folders?|downloads|directory|directories|documents|photos|pictures)\b", _F)
_BUILD_TOOL = re.compile(r"\b(build|create|make|write|generate|develop)\b.{0,40}\b(tool|utility|plugin|extension)\b", _F)
_BUILD_APP = re.compile(r"\b(build|create|make|develop|generate|scaffold|design)\b.{0,40}\b(app|application|web ?site|web ?app|web ?page|landing page|dashboard|game|api|backend|frontend|portal|calculator|to-?do|tracker|clone|platform|bot|cli)\b", _F)
_MODIFY = re.compile(r"\b(modify|update|refactor|change|edit|improve|extend|add (?:a |an )?(?:feature|button|page|endpoint|test))\b.{0,40}\b(project|app|application|codebase|repo|repository|website|site|files?)\b", _F)
_LEAD = r"^\s*(?:(?:please|pls|ok(?:ay)?|now|also|then|and|next|can you|could you|would you|will you|i (?:want|need|would like|'d like) (?:you )?to|let'?s)[\s,]+)*"
_EDIT_VERB = (r"(?:change|update|modify|edit|fix|add|remove|delete|replace|rename|improve|redesign|restyle|adjust|tweak|swap|increase|decrease|"
              r"enlarge|shrink|translate|rewrite|refactor|extend|insert|enhance|polish|simplify|reorder|resize|recolou?r|hide|animate)")
_EDIT_START = re.compile(_LEAD + _EDIT_VERB + r"\b", _F)
# Everyday verbs: "make the header blue" is an edit, "use Python to ..." is not, so these also need the project or a project word.
_WEAK_START = re.compile(_LEAD + r"(?:make|use|put|set|include|turn|move|cent(?:er|re))\b", _F)
# Clear change verbs that count anywhere in the sentence ("In the cafe project, change the colour ..."). Everyday verbs such as
# show/use/make/put/set only count at the start of a request, so ordinary chat is not mistaken for an edit.
_EDIT_ANY = re.compile(r"\b(?:change|update|modify|edit|fix|replace|rename|redesign|restyle|adjust|tweak|rewrite|refactor|recolou?r|resize|enlarge|shrink|reorder|"
                       r"simplify|enhance|polish|improve|add|remove|delete|swap|translate|animate)(?:e?d|s|ing)?\b", _F)
# Words that show a message is about something already built (used only to pick a project when none was named).
PROJECT_NOUN = re.compile(r"\b(project|app|application|web ?site|site|web ?page|page|game|calculator|dashboard|landing|header|footer|navbar|nav|menu|button|colou?rs?|theme|"
                          r"layout|font|style|css|html|script|heading|title|section|hero|background|animation|logo|form|image|card|link)s?\b", _F)
_NEW_THING = re.compile(r"\b(?:make|create|build|generate|develop|design|scaffold|write)\s+(?:me\s+)?(?:a|an|another|new)\b", _F)
_AUTOMATE = re.compile(r"\b(automate|automation|schedule|cron|every (?:day|week|hour|morning|night)|batch process|workflow)\b", _F)
_CREATE_FILE = re.compile(r"\b(create|make|write|save|generate)\b.{0,80}\b(file|script)\b|\b(file|script)\b.{0,80}\b(create|make|write|save|generate)\b", _F)
_EXECUTION_PROPOSAL = re.compile(r"\b(execution|run)\s+proposal\b|\bproposal\s+to\s+(?:run|execute)\b", _F)
_EXECUTE_CODE = re.compile(r"\b(run|execute|launch)\b.{0,60}\b(python|script|file|code|\w+\.py)\b|\b(test)\b.{0,50}\b(script|python file|code)\b", _F)
_ANALYZE = re.compile(
    r"\b(analy[sz]e|summari[sz]e|read|open|inspect|review|look at|check|list|show|find|search|describe)\b.{0,40}\b(files?|folders?|workspace|directory|directories|project|csv|xlsx|spreadsheet|pdf|docx|json|logs?)\b"
    r"|\b(what|which) files\b|\bwhat(?:'s| is) (?:in|inside)\b", _F)
_VERB_WITH_PATH = re.compile(r"\b(read|open|analy[sz]e|summari[sz]e|explain|show|check|what|review|inspect|tell|look|describe|find|print|cat|fix|debug)\b", _F)
_REPAIR = re.compile(r"\b(?:repair|correct|patch)\b.{0,100}\b(?:failure|failing|failed|broken|error|bug|exception|traceback|crash)\b|\bfix\b.{0,100}\b(?:failing|failed|broken)\b|\b(?:repair|correct|patch)\b.{0,80}\b(?:file|script|code)\b|\bfix\b.{0,80}\b(?:file|script|code)\b", _F)
_DEBUG = re.compile(r"\b(debug|diagnos(?:e|is|ing)|investigat(?:e|ion|ing)|root cause|bug|traceback|exception|stack ?trace|crash(?:es|ing)?|not working|doesn'?t work|fails?|failing|broken|error)\b", _F)
_CODING = re.compile(r"\b(code|function|class|script|regex|sql|algorithm|snippet|python|javascript|typescript|java|c\+\+|c#|rust|golang|html|css|react)\b", _F)
_WORKSPACE = re.compile(r"\b(workspace|project|folder|directory|repo|codebase|files?)\b", _F)


@dataclass(frozen=True)
class IntentResult:
    intent: str
    reasons: list[str] = field(default_factory=list)

    @property
    def needs_planning(self) -> bool:
        return self.intent in PLANNED


def named_paths(text: str, limit: int = 3) -> list[str]:
    """File-looking tokens the user typed (e.g. data/sales.csv), unique and in order."""
    seen: list[str] = []
    for m in PATH_RE.finditer(text):
        p = m.group(0)
        if p not in seen:
            seen.append(p)
    return seen[:limit]


def looks_like_edit(text: str) -> bool:
    t = text.strip()
    return bool(_EDIT_START.search(t) or _EDIT_ANY.search(t) or _WEAK_START.search(t))


def _names(text: str, project: str) -> bool:
    low = text.lower()
    return project.lower() in low or project.lower().replace("-", " ") in low


def classify_intent(text: str, focus_project: str | None = None) -> IntentResult:
    """`focus_project` is the project this conversation is about (if any); with it, a request that reads as a change
    (\"make the header blue\", \"add a contact page\") is an edit of that project rather than a new build."""
    t = text.strip()
    if "```" in t:  # pasted code: answer in chat, do not touch the workspace
        return IntentResult("coding_help", ["contains a pasted code block"])
    question = bool(_QUESTION.search(t))
    has_path = bool(PATH_RE.search(t))
    has_ws = bool(_WORKSPACE.search(t))

    if not question and focus_project and "```" not in t:
        is_new = bool(_NEW_THING.search(t) and (_BUILD_APP.search(t) or _BUILD_TOOL.search(t)))
        if not is_new and (_EDIT_START.search(t) or _MODIFY.search(t)
                           or ((_EDIT_ANY.search(t) or _WEAK_START.search(t)) and (_names(t, focus_project) or PROJECT_NOUN.search(t)))):
            return IntentResult("modify_project", [f"asks to change the project '{focus_project}'"])
    if not question:
        # Diagnose/investigate requests must outrank action words in safety constraints
        # such as "Do not modify, create, or delete files". Those are prohibitions,
        # not requests to modify a project.
        if _REPAIR.search(t) and has_path:
            return IntentResult("repair_code", ["asks to correct a failing named file"])
        if _DEBUG.search(t) and (has_ws or has_path):
            return IntentResult("debug", ["asks to diagnose a problem in a named workspace file or project"])
        # Explicit execution-proposal language must take precedence over the generic
        # "create ... file" pattern (e.g. "Create an execution proposal for file.py").
        if has_ws and (_EXECUTION_PROPOSAL.search(t) or _EXECUTE_CODE.search(t)):
            return IntentResult("execute_code", ["asks to create or approve a workspace Python execution proposal"])
        if _CREATE_FILE.search(t) and has_ws:
            return IntentResult("create_file", ["asks to create a workspace file"])
        for name, rx in (("organize_files", _ORGANIZE), ("build_tool", _BUILD_TOOL), ("build_app", _BUILD_APP)):
            if rx.search(t):
                return IntentResult(name, [f"matches the '{name}' pattern"])
        if _MODIFY.search(t) and (has_ws or has_path):
            return IntentResult("modify_project", ["asks to change an existing project or file"])
        if _AUTOMATE.search(t):
            return IntentResult("automate", ["asks to automate or schedule something"])
    if _ANALYZE.search(t):
        return IntentResult("analyze_files", ["asks to inspect files or the workspace"])
    if _DEBUG.search(t):  # before the generic "file + verb" rule so "fix the error in main.py" is a debug request
        if has_ws or has_path:
            return IntentResult("debug", ["reports a problem in a named file or project"])
        return IntentResult("coding_help", ["reports a problem but names no file"])
    if has_path and _VERB_WITH_PATH.search(t):
        return IntentResult("analyze_files", ["names a file and asks something about it"])
    if _CODING.search(t):
        return IntentResult("coding_help", ["programming question"])
    return IntentResult("chat", ["conversational"])
