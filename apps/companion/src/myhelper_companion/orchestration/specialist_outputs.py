import re
from typing import Annotated, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from myhelper_companion.repository.context import ContextSnippet


SPECIALIST_ROLES = ("research", "planning", "coding", "testing", "review")
ShortText = Annotated[str, Field(min_length=1, max_length=2000)]


class StrictOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SourceLocation(StrictOutput):
    path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class CommonOutput(StrictOutput):
    summary: ShortText
    confidence: Literal["certain", "uncertain"]
    sources: list[SourceLocation] = Field(max_length=32)


class ResearchOutput(CommonOutput):
    findings: list[ShortText] = Field(min_length=1, max_length=20)


class PlanningOutput(CommonOutput):
    steps: list[ShortText] = Field(min_length=1, max_length=20)


class LineEdit(StrictOutput):
    path: str = Field(min_length=1, max_length=500)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    old_lines: list[str] | None = Field(default=None, min_length=1, max_length=200)
    new_lines: list[str] = Field(min_length=1, max_length=200)


class NewFile(StrictOutput):
    path: str = Field(min_length=1, max_length=500)
    lines: list[str] = Field(min_length=1, max_length=200)


class CodingOutput(CommonOutput):
    patch: str | None = Field(default=None, min_length=1, max_length=24000)
    edits: list[LineEdit] = Field(default_factory=list, max_length=12)
    new_files: list[NewFile] = Field(default_factory=list, max_length=8)
    no_changes_reason: ShortText | None = None


class TestingOutput(CommonOutput):
    test_cases: list[ShortText] = Field(min_length=1, max_length=20)
    patch: str | None = Field(default=None, min_length=1, max_length=24000)


class Finding(StrictOutput):
    severity: Literal["info", "warning", "error"]
    description: ShortText


class ReviewOutput(CommonOutput):
    findings: list[Finding] = Field(max_length=20)


OUTPUT_TYPES = dict(zip(SPECIALIST_ROLES, (
    ResearchOutput, PlanningOutput, CodingOutput, TestingOutput, ReviewOutput,
)))


class SpecialistOutputError(ValueError):
    """A bounded, safe-to-display explanation of an invalid model artifact."""


_FIELDS = {"summary", "confidence", "sources", "path", "start_line", "end_line", "findings",
           "steps", "patch", "test_cases", "severity", "description", "edits", "old_lines",
           "new_lines", "no_changes_reason", "new_files", "lines"}
_ISSUES = {
    "missing": "required field is missing", "extra_forbidden": "unexpected field",
    "string_type": "must be text", "list_type": "must be a list", "int_type": "must be an integer",
    "literal_error": "value is outside the allowed choices", "json_invalid": "response is not valid JSON",
    "too_short": "too few items", "too_long": "too many items", "string_too_short": "text is too short",
    "string_too_long": "text is too long", "greater_than_equal": "number is below the minimum",
    "model_type": "must be a JSON object", "dict_type": "must be a JSON object",
}


def validation_summary(error: ValidationError) -> str:
    issues = []
    for item in error.errors(include_input=False, include_context=False, include_url=False)[:4]:
        # Extra field names and values may contain model-generated sensitive text.
        path = ".".join(str(part) if type(part) is int or part in _FIELDS else "field"
                        for part in item["loc"]) or "response"
        issues.append(path + " " + _ISSUES.get(item["type"], "has an invalid value"))
    return "; ".join(issues) + ". Prepare and send a new request to retry."
INSTRUCTIONS = {
    "research": "Investigate the request using the supplied repository evidence.",
    "planning": "Produce an ordered implementation plan using the research.",
    "coding": (
        "For existing files use edits with path, old_lines and new_lines. "
        "Copy the exact existing text from numbered_lines into old_lines, including spaces and quotes. "
        "Choose a unique sequence of lines. Include an unchanged neighboring line if needed. "
        "Do not calculate line numbers. MyHelper locates the copied lines. "
        "Each new_lines entry contains raw code only, without numbers or newline characters. "
        "Preserve the original leading spaces on every replacement line. Python indentation "
        "is part of the code; copy the indentation from the supplied source line. "
        "Replace at least one existing line with at least one new line. "
        "For new files use new_files with path and lines. Never write a diff. "
        "For review or investigation without a requested change, return empty edits and new_files "
        "and explain why no change is needed in no_changes_reason."
    ),
    "testing": (
        "Design concrete test cases for the request. Each case must name the behavior or input, "
        "the action and the observable expected result. Name the function and specific input or state. "
        "Return each test case as an object with scenario and expected fields. "
        "Cite the relevant implementation or tests. "
        "Optionally propose a unified diff for tests. No commands have been executed."
    ),
    "review": ("Review the request, prior findings and test plan for defects and risks. "
               "Each finding must describe a concrete observation and its impact. "
               "If no issue is found, explain what was checked and why it appears correct. "
               "Cite relevant implementation or test sources. Avoid claiming tests were run."),
}


def _compile_edits(edits: list[LineEdit], snippets: tuple[ContextSnippet, ...]) -> str:
    """Build a diff from exact, non-overlapping replacements in supplied source."""
    by_path: dict[str, list[LineEdit]] = {}
    for edit in edits:
        old_lines = edit.old_lines
        end = edit.end_line
        if not edit.start_line <= end < edit.start_line + 200:
            raise SpecialistOutputError("Choose a valid inclusive line range of at most 200 lines.")
        if any("\n" in line or "\r" in line or "\x00" in line for line in (*(old_lines or []), *edit.new_lines)):
            raise SpecialistOutputError("Edit lines must contain single lines of text.")
        if all(re.match(r"^\s*\d+:\s", line) for line in edit.new_lines):
            raise SpecialistOutputError("Remove display line numbers from new_lines. Return raw code only.")
        window = next((s for s in snippets if s.path == edit.path and s.start_line <= edit.start_line
                       and end <= s.end_line), None)
        if window is None:
            raise SpecialistOutputError("Edit is outside supplied source windows. Choose supplied lines.")
        offset = edit.start_line - window.start_line
        original = window.text.split("\n")[offset:offset + end - edit.start_line + 1]
        if len(original) != end - edit.start_line + 1:
            raise SpecialistOutputError("Edit is outside supplied source lines.")
        if old_lines is not None and original != old_lines:
            raise SpecialistOutputError("Edit old_lines do not match the supplied source. Copy them exactly.")
        if original == edit.new_lines:
            raise SpecialistOutputError("Edit does not change the supplied source.")
        by_path.setdefault(edit.path, []).append(edit.model_copy(update={"old_lines": original}))
    lines = []
    for path, changes in sorted(by_path.items()):
        lines.extend(("--- a/" + path, "+++ b/" + path))
        last_end, delta = 0, 0
        for edit in sorted(changes, key=lambda e: e.start_line):
            if edit.start_line <= last_end:
                raise SpecialistOutputError("Edits overlap. Use separate source ranges.")
            old_count, new_count = len(edit.old_lines), len(edit.new_lines)
            lines.append(f"@@ -{edit.start_line},{old_count} +{edit.start_line + delta},{new_count} @@")
            lines.extend("-" + line for line in edit.old_lines)
            lines.extend("+" + line for line in edit.new_lines)
            last_end = edit.start_line + old_count - 1
            delta += new_count - old_count
    patch = "\n".join(lines) + "\n"
    if len(patch) > 24000:
        raise SpecialistOutputError("Generated patch exceeds the size limit. Propose smaller edits.")
    return patch


def _compile_new_files(files: list[NewFile]) -> str:
    lines = []
    for file in files:
        if any(c in file.path for c in "\r\n\x00") or any(
            any(c in line for c in "\r\n\x00") for line in file.lines
        ):
            raise SpecialistOutputError("New file paths and lines must not contain control characters.")
        lines.extend(("--- /dev/null", "+++ b/" + file.path, f"@@ -0,0 +1,{len(file.lines)} @@"))
        lines.extend("+" + line for line in file.lines)
    patch = "\n".join(lines) + "\n"
    if len(patch) > 24000:
        raise SpecialistOutputError("Generated patch exceeds the size limit. Propose smaller files.")
    return patch


def _normalize_patch(patch: str) -> str:
    """Remove recognized presentation headers before strict source validation."""
    lines = patch.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and lines[-1] == "":
        lines.pop()
    if lines and re.fullmatch(r"```(?:diff|patch)?", lines[0], re.IGNORECASE):
        if len(lines) < 3 or lines[-1] != "```":
            raise ValueError("Unclosed patch fence")
        lines = lines[1:-1]
    result = []
    i = 0
    while i < len(lines):
        if not lines[i].startswith("diff --git "):
            result.append(lines[i])
            i += 1
            continue
        header = re.fullmatch(r"diff --git a/([^\s]+) b/([^\s]+)", lines[i])
        if not header or header[1] != header[2]:
            raise ValueError("Inconsistent git patch header")
        path = header[1]
        i += 1
        new_file = False
        if i < len(lines) and lines[i] == "new file mode 100644":
            new_file = True
            i += 1
        if i < len(lines) and re.fullmatch(r"index [0-9a-f]+\.\.[0-9a-f]+(?: 100644)?", lines[i]):
            i += 1
        expected_old = "--- /dev/null" if new_file else "--- a/" + path
        if i + 1 >= len(lines) or lines[i] != expected_old or lines[i + 1] != "+++ b/" + path:
            raise ValueError("Inconsistent git patch header")
        # Keep the file headers for the normal validator and execution service.
    return "\n".join(result) + "\n"


def _validate_patch(patch: str, snippets: tuple[ContextSnippet, ...],
                    new_file_allowed: Callable[[str], bool] | None = None) -> None:
    """Accept a conservative, verifiable subset of unified diffs."""
    lines = patch.splitlines()
    i = 0
    seen = set()
    changed = False
    while i < len(lines):
        if lines[i] == "--- /dev/null":
            if i + 2 >= len(lines) or not lines[i + 1].startswith("+++ b/"):
                raise ValueError("Invalid new file header")
            path = lines[i + 1][6:]
            if path in seen or new_file_allowed is None or not new_file_allowed(path):
                raise ValueError("New file path is not allowed")
            match = re.fullmatch(r"@@ -0,0 \+1,(\d+) @@", lines[i + 2])
            if not match or int(match[1]) < 1:
                raise ValueError("Invalid new file hunk")
            count = int(match[1])
            body = lines[i + 3:i + 3 + count]
            if len(body) != count or any(not line.startswith("+") for line in body):
                raise ValueError("Invalid new file contents")
            if path.lower().endswith(".py"):
                try:
                    compile("\n".join(line[1:] for line in body) + "\n", path, "exec", dont_inherit=True)
                except SyntaxError as error:
                    raise ValueError(f"Proposed Python file has invalid syntax at line {error.lineno} "
                                     f"({error.msg}). Preserve indentation.") from error
            seen.add(path)
            changed = True
            i += 3 + count
            continue
        if not lines[i].startswith("--- a/") or i + 1 >= len(lines):
            raise ValueError("Invalid patch header")
        path = lines[i][6:]
        if (not path or path in seen or "\\" in path or ":" in path
                or any(p in ("", ".", "..") for p in path.split("/"))
                or lines[i + 1] != "+++ b/" + path):
            raise ValueError("Patch must modify an existing supplied file")
        seen.add(path)
        i += 2
        hunks = 0
        last_end = 0
        line_offset = 0
        replacements = []
        while i < len(lines) and lines[i].startswith("@@ "):
            match = re.fullmatch(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?", lines[i])
            if not match:
                raise ValueError("Invalid patch hunk")
            start, old_count, new_start, new_count = (
                int(match[1]), int(match[2] or 1), int(match[3]), int(match[4] or 1),
            )
            if start < 1 or old_count < 1 or new_start < 1 or start <= last_end:
                raise ValueError("Unsupported or overlapping patch hunk")
            expected_start = start + line_offset if new_count else start + line_offset - 1
            if new_start != expected_start:
                raise ValueError("Inconsistent patch hunk position")
            window = next((s for s in snippets if s.path == path and s.start_line <= start
                           and start + old_count - 1 <= s.end_line), None)
            if window is None:
                raise ValueError("Patch exceeds supplied source windows")
            original = window.text.split("\n")[start - window.start_line:start - window.start_line + old_count]
            i += 1
            old, new, new_lines = [], 0, []
            while len(old) < old_count or new < new_count:
                if i >= len(lines) or not lines[i] or lines[i][0] not in " +-":
                    raise ValueError("Invalid patch body")
                prefix, content = lines[i][0], lines[i][1:]
                if prefix in " -":
                    old.append(content)
                if prefix in " +":
                    new += 1
                    new_lines.append(content)
                if prefix in "+-":
                    changed = True
                if len(old) > old_count or new > new_count:
                    raise ValueError("Invalid patch line counts")
                i += 1
            if old != original:
                raise ValueError("Patch does not match supplied source")
            replacements.append((start, old_count, new_lines))
            last_end = start + old_count - 1
            line_offset += new_count - old_count
            hunks += 1
        if not hunks:
            raise ValueError("Patch needs a hunk")
        if path.lower().endswith(".py"):
            window = next((s for s in snippets if s.path == path and s.start_line == 1
                           and s.end_line >= last_end), None)
            if window is not None:
                original_lines = window.text.split("\n")
                try:
                    compile("\n".join(original_lines) + "\n", path, "exec", dont_inherit=True)
                except SyntaxError:
                    # A partial source window may not be a standalone Python module.
                    pass
                else:
                    revised = original_lines.copy()
                    for start, count, new_lines in reversed(replacements):
                        revised[start - 1:start - 1 + count] = new_lines
                    try:
                        compile("\n".join(revised) + "\n", path, "exec", dont_inherit=True)
                    except SyntaxError as error:
                        raise ValueError(f"Proposed Python change has invalid syntax at line {error.lineno} "
                                         f"({error.msg}). Preserve indentation.") from error
    if not changed:
        raise ValueError("Patch contains no changes")


def validate_output(role: str, text: str, snippets: tuple[ContextSnippet, ...],
                    new_file_allowed: Callable[[str], bool] | None = None, *,
                    read_only: bool = False) -> tuple[dict, str | None]:
    try:
        output = OUTPUT_TYPES[role].model_validate_json(text)
    except ValidationError as error:
        raise SpecialistOutputError(validation_summary(error)) from None
    if read_only and role in ("coding", "testing") and (
        output.patch is not None or (role == "coding" and (output.edits or output.new_files))
    ):
        raise SpecialistOutputError("This request is read-only. Return findings without code changes.")
    if role == "coding" and (output.edits or output.new_files):
        if output.patch is not None:
            raise SpecialistOutputError("Use structured edits and new_files without a patch.")
        parts = []
        if output.edits:
            parts.append(_compile_edits(output.edits, snippets))
        if output.new_files:
            parts.append(_compile_new_files(output.new_files))
        output.patch = "".join(parts)
        if len(output.patch) > 24000:
            raise SpecialistOutputError("Generated patch exceeds the size limit. Propose smaller edits.")
    if role == "coding" and output.patch is None and not output.no_changes_reason:
        raise SpecialistOutputError("A null patch requires no_changes_reason. Explain why no patch is needed.")
    for source in output.sources:
        if source.end_line < source.start_line or not any(
            s.path == source.path and s.start_line <= source.start_line <= source.end_line <= s.end_line
            for s in snippets
        ):
            raise SpecialistOutputError("Source reference is outside supplied context. Choose only supplied source lines.")
    if role in ("coding", "testing") and output.patch is not None:
        try:
            output.patch = _normalize_patch(output.patch)
            _validate_patch(output.patch, snippets, new_file_allowed)
        except ValueError as error:
            message = str(error)
            if message == "Invalid patch header":
                message = "Patch must start with --- a/path and +++ b/path, or --- /dev/null for a new file"
            raise SpecialistOutputError(message.rstrip(".") + ". Prepare a new request with matching source lines.") from None
    reason = ("Patch proposal requires review" if role in ("coding", "testing") and output.patch is not None else
              "Uncertain output requires review" if output.confidence == "uncertain" or not output.sources else None)
    return output.model_dump(), reason
