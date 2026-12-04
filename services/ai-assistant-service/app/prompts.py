"""Versioned prompt templates loaded from the prompts/ folder (YAML). Prompts are assets, not code:
prompts/<template_id>/<version>.yaml  ->  id, version, description, system, few_shot[], user_template, params."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class PromptTemplate:
    id: str
    version: str
    description: str
    system: str
    user_template: str
    few_shot: list = field(default_factory=list)
    params: dict = field(default_factory=dict)
    json_output: bool = False

    def render(self, **values) -> list[dict]:
        """Build chat messages. Placeholders use {{name}} so JSON braces in prompts are safe."""
        user = self.user_template
        system = self.system
        for key, val in values.items():
            user = user.replace("{{" + key + "}}", str(val))
            system = system.replace("{{" + key + "}}", str(val))
        messages = [{"role": "system", "content": system.strip()}]
        for shot in self.few_shot:
            messages.append({"role": "user", "content": shot["user"].strip()})
            messages.append({"role": "assistant", "content": shot["assistant"].strip()})
        messages.append({"role": "user", "content": user.strip()})
        return messages


class PromptRegistry:
    def __init__(self, prompts_dir: str):
        self.dir = Path(prompts_dir)
        self.templates: dict[tuple[str, str], PromptTemplate] = {}
        self.reload()

    def reload(self) -> None:
        self.templates.clear()
        if not self.dir.exists():
            return
        for path in sorted(self.dir.glob("*/*.yaml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            t = PromptTemplate(id=data["id"], version=str(data["version"]), description=data.get("description", ""),
                               system=data["system"], user_template=data["user_template"],
                               few_shot=data.get("few_shot") or [], params=data.get("params") or {},
                               json_output=bool(data.get("json_output", False)))
            self.templates[(t.id, t.version)] = t

    def get(self, template_id: str, version: str) -> PromptTemplate:
        try:
            return self.templates[(template_id, version)]
        except KeyError:
            raise KeyError(f"Prompt template {template_id}/{version} not found in {self.dir}")

    def catalogue(self) -> list[dict]:
        return [{"id": t.id, "version": t.version, "description": t.description, "few_shot_examples": len(t.few_shot),
                 "json_output": t.json_output} for t in self.templates.values()]
