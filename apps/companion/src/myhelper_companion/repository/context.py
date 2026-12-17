from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
from typing import Sequence

from myhelper_companion.repository.content import read_project_text
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.repository.search import IndexedFile, RepositorySearcher


@dataclass(frozen=True)
class ContextSnippet:
    path: str
    start_line: int
    end_line: int
    text: str
    modified_time_ns: int
    stale: bool


def _render(snippets: Sequence[ContextSnippet]) -> str:
    return json.dumps(
        {"sources": [asdict(snippet) for snippet in snippets]},
        ensure_ascii=False, separators=(",", ":"),
    )


@dataclass(frozen=True)
class ContextBundle:
    snippets: tuple[ContextSnippet, ...]
    budget_chars: int
    truncated: bool
    skipped_files: int
    full_file_path: str | None = None

    def render(self) -> str:
        """Return the exact JSON text measured against the character budget."""
        return _render(self.snippets)

    @property
    def used_chars(self) -> int:
        return len(self.render())


@dataclass(frozen=True)
class _Candidate:
    file: IndexedFile
    lines: tuple[int, ...]
    score: tuple[int, int, int]
    matches_capped: bool
    content_matches: bool
    definition_match: bool = False


def _fit_snippet(
    file: IndexedFile, lines: list[str], seed: int, lower: int, upper: int,
    previous: list[ContextSnippet], budget: int, max_chars: int,
) -> ContextSnippet | None:
    def make(start: int, end: int) -> ContextSnippet:
        return ContextSnippet(
            file.entry.path, start, end, "\n".join(lines[start - 1:end]),
            file.entry.modified_time_ns, file.stale,
        )

    def fits(snippet: ContextSnippet) -> bool:
        return (snippet.end_line - snippet.start_line < 201
                and len(snippet.text) <= max_chars
                and len(_render([*previous, snippet])) <= budget)

    start = end = seed
    snippet = make(start, end)
    if not fits(snippet):
        return None
    left_open = right_open = True
    while (left_open and start > lower) or (right_open and end < upper):
        if left_open and start > lower:
            trial = make(start - 1, end)
            if fits(trial):
                start -= 1
                snippet = trial
            else:
                left_open = False
        if right_open and end < upper:
            trial = make(start, end + 1)
            if fits(trial):
                end += 1
                snippet = trial
            else:
                right_open = False
    return snippet


class RepositoryContextBuilder:
    def __init__(self, index: RepositoryIndexer):
        self.index = index
        self.searcher = RepositorySearcher(index)

    def build(
        self, root: Path, terms: Sequence[str], *, budget_chars: int = 12_000,
        surrounding_lines: int = 8, max_files: int = 8, max_snippets_per_file: int = 4,
        max_snippet_chars: int = 2_400, case_sensitive: bool = False,
        expected_root: Path | None = None, prefer_named_modules: bool = False,
        preferred_symbols: Sequence[str] = (),
        preferred_literals: Sequence[str] = (),
        whole_primary_file: bool = False,
    ) -> ContextBundle:
        if isinstance(terms, str) or not 1 <= len(terms) <= 16:
            raise ValueError("provide a sequence of 1 to 16 search terms")
        if any(not isinstance(term, str) or not term.strip() or len(term) > 512
               or "\n" in term or "\r" in term for term in terms):
            raise ValueError("terms must contain 1 to 512 characters on one line")
        if (budget_chars < len(_render([])) or not 0 <= surrounding_lines <= 50
                or not 1 <= max_files <= 50 or not 1 <= max_snippets_per_file <= 20
                or max_snippet_chars < 1):
            raise ValueError("invalid context limits")

        flags = 0 if case_sensitive else re.IGNORECASE
        unique: dict[str, str] = {}
        for term in terms:
            unique.setdefault(term if case_sensitive else term.casefold(), term)
        patterns = [re.compile(re.escape(term), flags) for term in unique.values()]
        combined = re.compile("|".join(pattern.pattern for pattern in patterns), flags)
        definitions = [
            re.compile(r"^\s*(?:class|(?:async\s+)?def|function|(?:export\s+)?(?:class|function|interface|type))\s+"
                       + re.escape(symbol) + r"\b", flags)
            for symbol in preferred_symbols if re.fullmatch(r"[A-Za-z_]\w*", symbol)
        ]
        literals = [re.compile(r"(?<![\w.])" + re.escape(token) + r"(?![\w.-])", flags)
                    for token in preferred_literals if token and len(token) <= 120]
        candidates: list[_Candidate] = []
        matched_files = skipped = 0

        with self.searcher.indexed_files(root, expected_root=expected_root) as (project_root, files):
            for file in files:
                content = read_project_text(project_root, file.entry, self.index.config.max_file_size_bytes)
                if content is None:
                    skipped += 1
                    continue
                lines = content.splitlines()
                if not lines:
                    continue
                path_matches = {i for i, pattern in enumerate(patterns) if pattern.search(file.entry.path)}
                text_matches = {i for i, pattern in enumerate(patterns) if pattern.search(content)}
                if not path_matches and not text_matches:
                    continue
                matching_lines: list[int] = []
                capped = False
                if text_matches:
                    for number, line in enumerate(lines, 1):
                        if combined.search(line):
                            if len(matching_lines) == 100:
                                capped = True
                                break
                            matching_lines.append(number)
                if not matching_lines and not path_matches:
                    continue
                definition_lines = []
                if definitions and Path(file.entry.path).suffix.lower() in {".py", ".ts", ".tsx", ".js", ".jsx"}:
                    definition_lines = [n for n, line in enumerate(lines, 1)
                                        if any(pattern.search(line) for pattern in definitions)][:20]
                if definition_lines:
                    detail_lines = [n for n, line in enumerate(lines, 1)
                                    if any(pattern.search(line) for pattern in literals)]
                    matching_lines = sorted(set(definition_lines + detail_lines[:100]))
                matched_files += 1
                candidates.append(_Candidate(
                    file, tuple(matching_lines or [1]),
                    (len(path_matches | text_matches), len(path_matches), len(matching_lines)),
                    capped, bool(matching_lines), bool(definition_lines),
                ))
                candidates.sort(key=lambda c: (
                    -int(c.definition_match),
                    -int(prefer_named_modules and Path(c.file.entry.path).stem.casefold() in
                         {term.casefold() for term in unique.values()}),
                    -c.score[0], -c.score[1], -c.score[2], c.file.entry.path,
                ))
                if len(candidates) > max_files:
                    candidates.pop()

            full_file_omitted = False
            if whole_primary_file and candidates:
                primary = candidates[0]
                named = (prefer_named_modules and
                         Path(primary.file.entry.path).stem.casefold() in {term.casefold() for term in unique.values()})
                if primary.definition_match or named:
                    content = read_project_text(project_root, primary.file.entry, self.index.config.max_file_size_bytes)
                    lines = content.splitlines() if content is not None else []
                    if lines:
                        full = ContextSnippet(primary.file.entry.path, 1, len(lines), "\n".join(lines),
                                              primary.file.entry.modified_time_ns, primary.file.stale)
                        # Reserve room for line numbers and the complete-file marker in chat.
                        numbered_size = len(_render([full])) + sum(len(str(n)) + 3 for n in range(1, len(lines) + 1)) + 32
                        if numbered_size <= budget_chars:
                            return ContextBundle((full,), budget_chars, matched_files > 1, skipped, full.path)
                    full_file_omitted = True

            snippets: list[ContextSnippet] = []
            truncated = matched_files > max_files or full_file_omitted
            for candidate in candidates:
                content = read_project_text(
                    project_root, candidate.file.entry, self.index.config.max_file_size_bytes
                )
                if content is None:
                    skipped += 1
                    truncated = True
                    continue
                lines = content.splitlines()
                previous_end = 0
                count = 0
                truncated |= candidate.matches_capped
                windows: list[tuple[int, int]] = []
                for seed in candidate.lines:
                    lower = max(1, seed - surrounding_lines)
                    upper = min(len(lines), seed + surrounding_lines)
                    if windows and lower <= windows[-1][1] + 1:
                        windows[-1] = (windows[-1][0], max(windows[-1][1], upper))
                    else:
                        windows.append((lower, upper))
                for seed in candidate.lines:
                    if seed > len(lines) or (candidate.content_matches and not combined.search(lines[seed - 1])):
                        truncated = True
                        continue
                    if seed <= previous_end:
                        continue
                    if count == max_snippets_per_file:
                        truncated = True
                        break
                    window = next((w for w in windows if w[0] <= seed <= w[1]), None)
                    if window is None:
                        truncated = True
                        continue
                    lower, upper = max(window[0], previous_end + 1), window[1]
                    snippet = _fit_snippet(
                        candidate.file, lines, seed, lower, upper,
                        snippets, budget_chars, max_snippet_chars,
                    )
                    if snippet is None:
                        truncated = True
                        continue
                    if snippet.start_line > lower or snippet.end_line < upper:
                        truncated = True
                    snippets.append(snippet)
                    previous_end = snippet.end_line
                    count += 1
            return ContextBundle(tuple(snippets), budget_chars, truncated, skipped)
