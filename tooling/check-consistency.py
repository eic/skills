#!/usr/bin/env python3
"""Check cross-references that the JSON schemas cannot express."""
import json
import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "copilot-plugin"
MANIFESTS = [
    ROOT / "plugin.json",
    ROOT / ".claude-plugin" / "plugin.json",
    ROOT / ".claude-plugin" / "marketplace.json",
    ROOT / ".codex-plugin" / "plugin.json",
    ROOT / ".codex-plugin" / "marketplace.json",
    ROOT / ".cursor-plugin" / "plugin.json",
    ROOT / ".cursor-plugin" / "marketplace.json",
]


def load_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_front_matter(path: Path):
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    if end == -1:
        return None
    return yaml.safe_load(text[4:end])


def load_definitions(directory: str, failures: list):
    definitions = {}
    for path in sorted((ROOT / directory).rglob("*.yaml")):
        content = load_yaml(path)
        def_id = content["metadata"]["id"]
        rel = path.relative_to(ROOT)
        if path.stem != def_id:
            failures.append(f"{rel}: file name does not match id '{def_id}'")
        if def_id in definitions:
            failures.append(f"{rel}: duplicate id '{def_id}' (also {definitions[def_id][0]})")
        definitions[def_id] = (rel, content)
    return definitions


def check_rendered(definitions, rendered_path, failures: list):
    """Each definition must have a rendered Markdown copy with matching front matter."""
    for def_id, (rel, content) in definitions.items():
        path = rendered_path(def_id)
        if not path.is_file():
            failures.append(f"{rel}: missing {path.relative_to(ROOT)}")
            continue
        front = load_front_matter(path)
        if front is None:
            failures.append(f"{path.relative_to(ROOT)}: missing YAML front matter")
            continue
        if front.get("name") != def_id:
            failures.append(f"{path.relative_to(ROOT)}: name '{front.get('name')}' != id '{def_id}'")
        if front.get("description") != content["spec"]["purpose"]:
            failures.append(f"{path.relative_to(ROOT)}: description differs from spec.purpose in {rel}")


def main() -> int:
    failures = []
    agents = load_definitions("agents", failures)
    skills = load_definitions("skills", failures)
    packs = load_definitions("packs", failures)

    for rel, pack in packs.values():
        spec = pack["spec"]
        for agent_id in spec.get("agents", []):
            if agent_id not in agents:
                failures.append(f"{rel}: unknown agent '{agent_id}'")
        for skill_id in spec.get("skills", []):
            if skill_id not in skills:
                failures.append(f"{rel}: unknown skill '{skill_id}'")
        for prompt in spec.get("prompts", []):
            if not (ROOT / prompt).is_file():
                failures.append(f"{rel}: missing prompt '{prompt}'")

    check_rendered(skills, lambda i: PLUGIN / "skills" / i / "SKILL.md", failures)
    check_rendered(agents, lambda i: PLUGIN / "agents" / f"{i}.agent.md", failures)
    for path in sorted((PLUGIN / "skills").glob("*/SKILL.md")):
        if path.parent.name not in skills:
            failures.append(f"{path.relative_to(ROOT)}: no matching definition in skills/")
    for path in sorted((PLUGIN / "agents").glob("*.agent.md")):
        if path.name.removesuffix(".agent.md") not in agents:
            failures.append(f"{path.relative_to(ROOT)}: no matching definition in agents/")

    versions = {}
    for path in MANIFESTS:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        version = manifest.get("version") or manifest.get("metadata", {}).get("version")
        versions[str(path.relative_to(ROOT))] = version
    if len(set(versions.values())) > 1:
        failures.append("plugin manifest versions differ: " + ", ".join(f"{p}={v}" for p, v in versions.items()))

    if failures:
        print("Consistency check failed:")
        for failure in failures:
            print(f" - {failure}")
        return 1
    print("All cross-references are consistent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
