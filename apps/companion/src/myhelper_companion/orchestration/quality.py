"""Conservative quality checks for specialist artifacts."""
import re


_PLACEHOLDERS = {"reviewed", "review complete", "looks good", "all good", "ok", "okay", "none",
                 "check value", "check it", "test", "test case", "validate output"}
_EXPECTED = re.compile(r"\b(assert|expect(?:ed|s)?|should|must|returns?|raises?|rejects?|equals?|ensures?|"
                       r"verify|verifies|confirm|confirms|unchanged|fails?|succeeds?|removed|preserved)\b", re.I)


def _vague(text: str) -> bool:
    normalized = " ".join(re.findall(r"[a-z0-9]+", text.casefold()))
    return normalized in _PLACEHOLDERS or len(normalized.split()) < 4


def _repeats_scenario(scenario: str, expected: str) -> bool:
    def words(value: str) -> set[str]:
        return set(re.findall(r"[a-z0-9]+", value.casefold()))
    first, second = words(scenario), words(expected)
    return bool(first and second and len(first & second) / len(first | second) >= 0.8)


def _concrete_call(scenario: str, expected: str) -> bool:
    call = re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\s*\(.*\)", scenario.strip())
    result = re.fullmatch(r"(?:-?\d+(?:\.\d+)?|true|false|none|\[\]|\{\})", expected.strip(), re.I)
    return bool(call and result)


def quality_warnings(role: str, artifact: dict, terms: list[str], prior: list[dict]) -> list[str]:
    """Flag weak outputs for human review without treating heuristics as proof."""
    if role not in ("testing", "review"):
        return []
    warnings = []
    if role == "testing":
        cases = artifact.get("test_cases", [])
        def weak_case(case: str) -> bool:
            if case.startswith("Scenario: ") and ". Expected: " in case:
                scenario, expected = case.removeprefix("Scenario: ").split(". Expected: ", 1)
                if _concrete_call(scenario, expected):
                    return False
                return _vague(scenario) or _vague(expected) or _repeats_scenario(scenario, expected)
            return _vague(case) or not _EXPECTED.search(case)
        if not cases or any(weak_case(case) for case in cases):
            warnings.append("Test cases should describe an action and an observable expected result.")
    else:
        findings = artifact.get("findings", [])
        if not findings or any(_vague(f["description"]) or len(f["description"].strip()) < 24 for f in findings):
            warnings.append("Review findings need a concrete observation, its impact, or a reason no issue was found.")
    paths = {s["path"] for s in artifact.get("sources", [])}
    relevant = [term.casefold() for term in terms if len(term) >= 3]
    matches = lambda path: any(term in path.casefold() for term in relevant)
    prior_paths = {s["path"] for p in prior for s in p.get("sources", [])}
    relevant_prior = {path for path in prior_paths if matches(path)}
    if not paths or (relevant and not any(matches(path) for path in paths)
                     and not paths.intersection(relevant_prior or prior_paths)):
        warnings.append("Cited sources may be unrelated to the request. Check the implementation and its tests.")
    return warnings
