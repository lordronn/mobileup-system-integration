"""Independent profile creation from an explicitly reviewed snapshot."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from new_project import ROOT, _git, _reusable, configure
from memory import project_root, memory_path, git_output
from project_identity import safe_path, read_identity, probe_database, unique_pairs
from skill_integrity import require_skills
from workflow_evidence import validate_local_file, _read_regular

PROFILES = {"standard": "Nuxt/Vue + NestJS/TypeScript + PostgreSQL/Prisma",
            "java-spring-react": "Java/Spring + React/TypeScript + PostgreSQL"}
COMMON = (
    "AGENTS.md", "SKILLS.md", "philosophy.md", ".gitignore", "README.md",
    "docs/SPEC.md", "docs/WORKFLOW.md", "docs/TEAM.md", "docs/MEMORY.md",
    "docs/DESIGN-SKILLS.md", "docs/SKILL-PROVENANCE.md", "docs/SKILL-BASELINE.json",
    ".codex/config.toml",
    *(f".codex/agents/{name}.toml" for name in
      ("architect", "backend", "frontend", "reviewer", "tester", "verifier")),
    *(f"tools/{name}.py" for name in ("memory", "project_identity", "skill_integrity",
                                      "workflow_evidence", "workflow_commit", "new_project", "profile_project")),
)
STARTER = ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", "compose.yaml",
           ".env.example", ".node-version", ".nvmrc", ".prettierignore", "tsconfig.json")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def source_root(source):
    root = safe_path(source, directory=True)
    if project_root(root) != root or Path(
            _git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve() != root:
        raise ValueError("Select the exact canonical template checkout")
    identity = read_identity(root)
    probe_database(memory_path(root), identity)
    require_skills(root)
    return root, identity


def read_input(root, name):
    expected = validate_local_file(root, name, source=True)
    buffer = io.BytesIO()
    actual = _read_regular(root, Path(name), output=buffer)
    if expected != actual:
        raise ValueError(f"Profile input changed while reading: {name}")
    return actual, buffer.getvalue()


def entry(path, data, mode=0o644):
    return {"path": path, "sha256": sha256(data), "size": len(data), "mode": mode}


def input_paths(root, profile):
    if profile not in PROFILES:
        raise ValueError("Unknown project profile")
    _, raw = read_input(root, "docs/SKILL-BASELINE.json")
    baseline = json.loads(raw, object_pairs_hook=unique_pairs)
    names = set(COMMON) | {item["path"] for item in baseline["files"]}
    if profile == "standard":
        paths = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        for raw_path in paths.split(b"\0"):
            if not raw_path:
                continue
            path = Path(raw_path.decode())
            if _reusable(path) and (
                    path.parts[0] in {"apps", "scripts", "tests"}
                    or (len(path.parts) == 1 and path.name in STARTER)
                    or (len(path.parts) == 1 and path.name.startswith(
                        ("eslint.config.", "prettier.config.", "playwright.config.")))):
                names.add(path.as_posix())
        if not set(STARTER[:5]).issubset(names) or not any(n.startswith("apps/") for n in names):
            raise ValueError("Standard starter inputs are incomplete")
    return sorted(names)


def section(text, heading, stop):
    return heading + text.split(heading, 1)[1].split(stop, 1)[0]


def generated_outputs(profile, sources):
    def text(name):
        return sources[name][1].decode("utf-8")

    workflow = re.sub(r"(?m)^Технический проект изоляции/целостности остаётся .*\n\n", "",
                      text("docs/WORKFLOW.md"))
    team = text("docs/TEAM.md").replace("[проверке делегации](ADR/002-agent-roles.md)",
                                        "[порядке работы](WORKFLOW.md)")
    memory = text("docs/MEMORY.md").split("## Новый проект", 1)[0]
    memory = memory.replace("PostgreSQL хранит заметки приложения.",
                            "Хранилище приложения определяется после согласования требований.")
    memory += ("## Новый проект\n\nДля создания других экземпляров используйте исходную фабрику "
               "и её профильный запуск. Этот экземпляр имеет собственную историю и контекст. "
               "Примеры команд выше иллюстрируют интерфейс памяти.\n")
    scope = ("Демонстрационная стартовая основа с собственными будущими требованиями."
             if profile == "standard" else "Чистый проект без готового приложения или runtime.")
    spec = (
        "# Спецификация нового проекта\n\n"
        "**Статус: ожидает постановки и согласования пользователя.**\n\n"
        f"Профиль: {PROFILES[profile]}. {scope}\n\n"
        "Исходный запрос предоставляется отдельно в новом чате. "
        "Предметные требования, сценарии, контракты и критерии приёмки формируются заново. "
        "Согласованных продуктовых требований пока нет.\n\n"
        + section(text("docs/SPEC.md"), "## 5. Скиллы", "## 6. Модели")
        + section(text("docs/SPEC.md"), "## 6. Модели", "## 7. Гибридная память")
    )
    catalog = text("SKILLS.md") + (
        "\n## Применимость в этом экземпляре\n\n"
        f"Профиль: {PROFILES[profile]}. Все установленные инструкции доступны в точных "
        "ранее утверждённых версиях. Применять только при совместимом стеке и в области "
        "соответствующего подтверждения. Стековые инструкции других профилей и "
        "исторические проверки демо не задают требований нового продукта.\n")
    outputs = {"docs/WORKFLOW.md": workflow, "docs/TEAM.md": team, "docs/MEMORY.md": memory,
               "docs/SPEC.md": spec, "docs/FEATURES.md": "# Карта функций\n\nОжидает постановки.\n",
               "GLOSSARY.md": "# Словарь проекта\n\nТермины уточняются при постановке.\n",
               "docs/ACCEPTANCE.md": "# Приёмка нового проекта\n\nОжидает критериев и проверок.\n",
               "SKILLS.md": catalog, "docs/PROFILE.md": f"# Профиль проекта\n\nСтек: {PROFILES[profile]}. {scope}\n"}
    if profile == "java-spring-react":
        outputs["README.md"] = (
            "# Новый независимый проект\n\nJava/Spring + React/TypeScript + PostgreSQL. "
            "Приложение не создано. Откройте этот каталог как отдельный проект и "
            "предоставьте исходное задание.\n\n"
            "Проверьте `python3 tools/memory.py root` и `python3 tools/skill_integrity.py check`. "
            "См. [профиль](docs/PROFILE.md), [правила](AGENTS.md) и [постановку](docs/SPEC.md).\n")
        for role, description in (
                ("backend", "Java/Spring, серверное API, PostgreSQL и транзакции."),
                ("frontend", "React/TypeScript, адаптивный доступный интерфейс.")):
            filename = f".codex/agents/{role}.toml"
            outputs[filename] = re.sub(r'(?m)^description = .*$', f'description = "{description}"',
                                       text(filename))
    else:
        readme = text("README.md")
        readme = (readme.split("## Новый проект", 1)[0] + "\n## Проверки и работа с Codex"
                  + readme.split("## Проверки и работа с Codex", 1)[1])
        readme = readme.replace(
            "Исторические результаты приёмки шаблона находятся в `docs/ACCEPTANCE.md`.",
            "Приёмка этого экземпляра в `docs/ACCEPTANCE.md` ожидает согласованных критериев и проверок.")
        outputs["README.md"] = (
            "# Демонстрационная стартовая основа\n\n"
            "Новые требования ещё не согласованы. Демо показывает доступный стек.\n\n" + readme)
    return {name: value.encode("utf-8") for name, value in outputs.items()}


def collect(source, profile):
    root, identity = source_root(source)
    names = input_paths(root, profile)
    sources = {name: read_input(root, name) for name in names}
    selected = {name: (data, info["mode"]) for name, (info, data) in sources.items()}
    for name, data in generated_outputs(profile, sources).items():
        selected[name] = (data, 0o644)
    manifest = {"format": 1, "profile": profile, "source_uuid": identity,
                "inputs": [sources[name][0] for name in names],
                "outputs": [entry(name, data, mode)
                            for name, (data, mode) in sorted(selected.items())]}
    if input_paths(root, profile) != names or any(
            validate_local_file(root, name, source=True) != sources[name][0] for name in names):
        raise ValueError("Profile source changed; review a fresh plan")
    require_skills(root)
    return root, manifest, selected


def plan(profile, manifest_path, source=ROOT):
    root, manifest, _ = collect(source, profile)
    target = safe_path(manifest_path, missing=True)
    if root == target or root in target.parents:
        raise ValueError("Place review manifest outside the source checkout")
    content = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    with target.open("xb") as out:
        out.write(content)
    return {"manifest": str(target), "sha256": sha256(content), "profile": profile,
            "source_uuid": manifest["source_uuid"], "files": len(manifest["outputs"])}


def create(name, destination, manifest_path, digest, source=ROOT):
    if not name.strip() or len(name) > 100 or "\n" in name:
        raise ValueError("Provide a nonempty project name of up to 100 characters")
    manifest_path = safe_path(manifest_path)
    buffer = io.BytesIO()
    _read_regular(manifest_path.parent, Path(manifest_path.name), output=buffer)
    raw = buffer.getvalue()
    if sha256(raw) != digest:
        raise ValueError("Reviewed manifest SHA-256 does not match")
    approved = json.loads(raw, object_pairs_hook=unique_pairs)
    if not isinstance(approved, dict):
        raise ValueError("Invalid profile manifest")
    root, current, selected = collect(source, approved.get("profile"))
    if current != approved:
        raise ValueError("Reviewed manifest no longer matches profile inputs and outputs")
    target = safe_path(destination, missing=True, directory=True)
    if target == root or target in root.parents or root in target.parents:
        raise ValueError("Destination must be independent of source")
    if target.exists() and any(target.iterdir()):
        raise ValueError("Destination must be new or empty")
    ancestor = target.parent
    while not ancestor.exists():
        ancestor = ancestor.parent
    if git_output(ancestor, "rev-parse", "--show-toplevel") or any(
            os.path.lexists(parent / ".project-memory/project-id.json")
            for parent in (ancestor, *ancestor.parents)):
        raise ValueError("Destination is inside an existing project")
    target.mkdir(parents=True, exist_ok=True)
    for relative, (data, mode) in sorted(selected.items()):
        file = target / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        safe_path(file, missing=True)
        with file.open("xb") as out:
            out.write(data)
        file.chmod(mode)
    require_skills(target)
    subprocess.run(["git", "init", "--initial-branch=main", "--template=", str(target)],
                   check=True, stdout=subprocess.DEVNULL)
    subprocess.run([sys.executable, str(target / "tools/memory.py"), "init"],
                   cwd=target, check=True, stdout=subprocess.DEVNULL)
    identity = read_identity(target)
    if identity == current["source_uuid"]:
        raise ValueError("New project identity must be independent")
    if current["profile"] == "standard":
        configure(target, name, root)
    return {"profile": current["profile"], "path": str(target), "project_id": identity,
            "files": len(selected), "manifest_sha256": digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    preview = commands.add_parser("plan")
    preview.add_argument("--profile", choices=PROFILES, required=True)
    preview.add_argument("--manifest", type=Path, required=True)
    start = commands.add_parser("create")
    start.add_argument("name")
    start.add_argument("destination", type=Path)
    start.add_argument("--manifest", type=Path, required=True)
    start.add_argument("--sha256", required=True)
    args = parser.parse_args()
    try:
        result = (plan(args.profile, args.manifest) if args.command == "plan" else
                  create(args.name, args.destination, args.manifest, args.sha256))
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"profile_project: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
