"""Smoke-test coding output against a local Ollama model using synthetic source."""
import argparse
from pathlib import Path

from myhelper_companion.llm.config import ProviderSettings
from myhelper_companion.llm.providers import JsonTransport, OllamaProvider
from myhelper_companion.orchestration.specialist_outputs import SpecialistOutputError
from myhelper_companion.orchestration.specialists import SpecialistAgent
from myhelper_companion.repository.context import ContextSnippet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--show-output", action="store_true", help="Print the synthetic model response")
    args = parser.parse_args()
    snippets = (ContextSnippet("math_demo.py", 1, 3, "def add(a, b):\n    return a + b\n", 1, False),)
    agent = SpecialistAgent("coding")
    provider = OllamaProvider(ProviderSettings("ollama", args.model), JsonTransport())
    request = agent.request("Change add to subtract in this example.", snippets, [])
    response = provider.chat(request)
    if args.show_output:
        print(response.text)
    try:
        artifact, _ = agent.validate(response.text, snippets, Path.cwd(), None)
    except SpecialistOutputError as error:
        print("FAIL:", error)
        raise SystemExit(1) from None
    if not artifact.get("patch"):
        print("FAIL: model returned no patch for the requested change")
        raise SystemExit(1)
    if "+    return a - b" not in artifact["patch"] or "+2:" in artifact["patch"]:
        print("FAIL: generated patch does not contain the expected raw code")
        raise SystemExit(1)
    print("PASS: local coding response produced a validated patch")


if __name__ == "__main__":
    main()
