import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agents import FunctionTool, function_tool
from agents.sandbox.capabilities.skills import LazySkillSource, SkillMetadata, Skills
from agents.sandbox.entries import LocalDir
from agents.sandbox.errors import SkillsConfigError
from agents.sandbox.manifest import Manifest
from agents.sandbox.session.base_sandbox_session import BaseSandboxSession
from agents.sandbox.types import User
from agents.sandbox.workspace_paths import SandboxPathGrant

from ..config import Config, plugin_config

_MAX_SKILL_READ_BYTES = 64 * 1024


@dataclass(frozen=True)
class SkillSpec:
    """Indexed SKILL.md metadata without eagerly loading full skill bodies into prompts."""

    name: str
    description: str
    root_dir: Path
    skill_md_path: Path


def _parse_frontmatter(path: Path) -> SkillSpec:
    text = path.read_text(encoding="utf-8")
    name = path.parent.name
    desc = ""
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            for raw_line in parts[1].splitlines():
                line = raw_line.strip()
                if ":" not in line or line.startswith("#"):
                    continue
                k, _, v = line.partition(":")
                val = v.strip().strip('"').strip("'")
                if k.strip() == "name" and val:
                    name = val
                elif k.strip() == "description" and val:
                    desc = val
    return SkillSpec(
        name=name,
        description=desc,
        root_dir=path.parent.resolve(),
        skill_md_path=path.resolve(),
    )


class SkillCatalog:
    """Metadata-only catalog of SKILL.md directories scanned from uniagent_skills_dirs."""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._skills: dict[str, SkillSpec] = {}
        self._loaded = False

    def reload(self) -> int:
        found: dict[str, SkillSpec] = {}
        for raw_dir in self._cfg.uniagent_skills_dirs:
            root = Path(raw_dir)
            if not root.is_dir():
                continue
            for md in sorted(root.rglob("SKILL.md")):
                try:
                    if not stat.S_ISREG(md.stat(follow_symlinks=False).st_mode):
                        continue
                except OSError:
                    continue
                spec = _parse_frontmatter(md)
                found[spec.name] = spec
        self._skills = found
        self._loaded = True
        return len(found)

    def ensure_loaded(self) -> None:
        if not self._loaded:
            self.reload()

    def get(self, name: str) -> SkillSpec | None:
        self.ensure_loaded()
        return self._skills.get(name.strip())

    def list_specs(self) -> list[SkillSpec]:
        self.ensure_loaded()
        return [self._skills[k] for k in sorted(self._skills)]


class ScopedLazySkillSource(LazySkillSource):
    """Per-turn RBAC-filtered SDK LazySkillSource for SandboxAgent."""

    allowed_skills: dict[str, tuple[str, str]]

    def list_skill_metadata(
        self,
        *,
        skills_path: str,
        source_grants: tuple[SandboxPathGrant, ...] = (),
    ) -> list[SkillMetadata]:
        _ = source_grants
        return [
            SkillMetadata(
                name=name,
                description=desc or "No description provided.",
                path=Path(skills_path) / name,
            )
            for name, (desc, _) in sorted(self.allowed_skills.items())
        ]

    async def load_skill(
        self,
        *,
        skill_name: str,
        session: BaseSandboxSession,
        skills_path: str,
        user: str | User | None = None,
    ) -> dict[str, str]:
        entry = self.allowed_skills.get(skill_name)
        if entry is None:
            raise SkillsConfigError(
                message="skill is not authorized or not found in current turn",
                context={"skill_name": skill_name},
            )
        _, host_root = entry
        dest = Path(session.state.manifest.root) / Path(skills_path) / skill_name
        await LocalDir(src=Path(host_root)).apply(
            session,
            dest,
            base_dir=Path.cwd(),
            user=user,
        )
        return {
            "status": "loaded",
            "skill_name": skill_name,
            "path": f"{skills_path}/{skill_name}",
        }


def format_skills_index(skills: list[SkillSpec]) -> str:
    """Render a compact progressive-disclosure skill index (no full bodies)."""
    lines = [
        "## Skills",
        "Available skills for this turn. Call `read_skill(skill_name, file='SKILL.md')` "
        "only when the request matches a skill:",
    ]
    for spec in skills:
        desc = spec.description or "No description provided."
        lines.append(f"- {spec.name}: {desc}")
    return "\n".join(lines)


def make_read_skill_tool(allowed_skills: list[SkillSpec]) -> FunctionTool:
    """Create a turn-scoped read-only tool for progressive skill disclosure on regular Agents."""
    by_name = {spec.name: spec for spec in allowed_skills}

    @function_tool(name_override="read_skill")
    async def _read_skill(skill_name: str, file: str = "SKILL.md") -> str:
        """Read SKILL.md or a reference file inside an authorized skill directory."""
        spec = by_name.get(skill_name.strip())
        if spec is None:
            return f"Error: skill '{skill_name}' is not available in this turn."
        rel = (file or "SKILL.md").strip()
        if not rel or rel.startswith(("/", "\\")):
            return "Error: file path must be relative to the skill root."
        target = (spec.root_dir / rel).resolve()
        if not target.is_relative_to(spec.root_dir):
            return "Error: path traversal outside skill directory is forbidden."
        if not target.is_file():
            return f"Error: file '{rel}' not found in skill '{spec.name}'."
        raw = target.read_bytes()
        if len(raw) > _MAX_SKILL_READ_BYTES:
            return (
                raw[:_MAX_SKILL_READ_BYTES].decode("utf-8", errors="replace")
                + "\n... [truncated]"
            )
        return raw.decode("utf-8", errors="replace")

    return _read_skill


def make_sandbox_skill_overrides(
    agent: Any,
    allowed_skills: list[SkillSpec],
    *,
    skills_path: str = ".agents",
) -> dict[str, Any]:
    """Build native SandboxAgent capabilities + read-only manifest grants for allowed skills."""
    source = ScopedLazySkillSource(
        allowed_skills={
            spec.name: (spec.description, str(spec.root_dir)) for spec in allowed_skills
        }
    )
    existing_caps = [
        cap for cap in getattr(agent, "capabilities", ()) if not isinstance(cap, Skills)
    ]
    existing_caps.append(Skills(lazy_from=source, skills_path=skills_path))

    manifest = getattr(agent, "default_manifest", None)
    base_manifest = manifest.model_copy(deep=True) if isinstance(manifest, Manifest) else Manifest()
    grants = list(base_manifest.extra_path_grants)
    existing_hosts = {g.host_path for g in grants}
    for spec in allowed_skills:
        host_str = str(spec.root_dir)
        if host_str not in existing_hosts:
            grants.append(
                SandboxPathGrant(
                    path=f"/{skills_path.strip('/')}/{spec.name}",
                    host_path=host_str,
                    read_only=True,
                    description=f"Skill directory '{spec.name}'",
                )
            )
            existing_hosts.add(host_str)
    base_manifest.extra_path_grants = tuple(grants)
    return {"capabilities": existing_caps, "default_manifest": base_manifest}


skill_catalog = SkillCatalog(plugin_config)
