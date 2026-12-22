#!/usr/bin/env python3
"""Render declared agents into the files a Hermes container runs.

Input (all in the repo):
  project.yaml                    project-wide settings (timezone, owner, model, deploy, secrets)
  agents/<name>/agent.yaml        one agent: scope, access, secrets, memory, tasks
  presets/roles/<role>.yaml       optional base an agent extends with `role:`
  presets/tasks/<preset>.yaml     optional base a task extends with `preset:`
  soul/*.md                       Custom role's starting text, default guardrails and style
  skills/<name>/                  shared skills an agent lists under access.skills
  scripts/<file>                  task scripts (`script:`) and helpers
  plugins/<name>/                 gateway plugins an agent lists under access.plugins

Output, one directory per agent under --out:
  config.yaml     Hermes config (mounted read-only)
  SOUL.md         persona, scope, limits and shared guardrails (mounted read-only)
  jobs.json       declared scheduled tasks, seeded into cron/jobs.json when they change
  env             non-secret environment variables (KEY=VALUE)
  secrets.tsv     ENV_KEY <TAB> secret id <TAB> required|optional
  run.json        container settings for the host
  files/          skills, scripts and plugins copied into the agent's data dir
  checksum        hash of everything above; the host restarts the agent when it changes

The renderer fails closed. A chat surface without an allow-list, a write posture
without named writes, or a task that points at a missing skill stops the render,
so a mistake never reaches a running agent.

Runs on Python 3.9+ with PyYAML or ruamel.yaml (the Hermes image ships ruamel).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

try:  # PyYAML on the host or a laptop
    import yaml as _pyyaml

    def load_yaml(text):
        return _pyyaml.safe_load(text)

    def dump_yaml(data):
        return _pyyaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000)

except ImportError:  # ruamel.yaml inside the Hermes image
    import io

    from ruamel.yaml import YAML

    def load_yaml(text):
        return YAML(typ="safe").load(text)

    def dump_yaml(data):
        y = YAML(typ="safe")
        y.default_flow_style = False
        y.allow_unicode = True
        y.width = 1000
        buf = io.StringIO()
        y.dump(data, buf)
        return buf.getvalue()


NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
CRON_FIELD_RE = re.compile(r"^[0-9*/,\-]+$")
SLACK_ID_RE = re.compile(r"^[UW][A-Z0-9]{6,}$")
POSTURES = ("read-only", "scoped-write")
PLATFORMS = ("slack", "telegram")
# Hermes scrubs env vars that share a name with its own provider credentials, even
# when a skill declares them. Workspace credentials must use other names.
RESERVED_ENV = ("GITHUB_TOKEN", "GH_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
# Env keys an agent's `env:` may not set: the renderer owns them, or they would open
# a chat surface to everyone and undo the allow-list check.
# Placeholder admin id that matches nobody: Hermes treats an empty admin list as "anyone".
NO_ADMIN = "nobody"
GATE_ENV_RE = re.compile(r"(_ALLOWED_USERS|_PEER_BOTS|_ALLOWED_CHATS|_HOME_CHANNEL|ALLOW_ALL.*|^HERMES_.*|^AGENT_.*|^TZ|^GITHUB_ORG)$")
# The placeholder in soul/guardrails.md that an agent's own hardLimits fill.
ROLE_RESTRICTIONS_RE = re.compile(r"\n### Role-specific restrictions\n\n<[^>\n]+>\n")
SOUL_MAX_CHARS = 30000  # matches context_file_max_chars below; longer files lose their middle
DEFAULT_IMAGE = "hermes-agent-local"


class RenderError(Exception):
    pass


def fail(agent, msg):
    raise RenderError(f"agent {agent!r}: {msg}")


def deep_merge(base, over):
    """Merge `over` onto `base`. Dicts merge, everything else replaces."""
    out = copy.deepcopy(base)
    for key, val in (over or {}).items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], val)
        else:
            out[key] = copy.deepcopy(val)
    return out


def read_yaml(path):
    try:
        return load_yaml(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        raise RenderError(f"missing file {path}")


def kebab(key):
    return key.lower().replace("_", "-")


# ── Base Hermes config ────────────────────────────────────────────────────────
# Every key below is one the reference fleets run on Hermes v0.22.5. Do not add
# keys from memory: check https://hermes-agent.nousresearch.com/docs/ and
# `--help` in the container first (see CLAUDE.md, "Read the docs first").
BASE_CONFIG = {
    # Schema version of the Hermes release pinned in runtime/image/Dockerfile
    # (v0.22.5 = 51). Without it Hermes treats the file as pre-v12 and warns on
    # every boot. Bump both together; read the new value from
    # hermes_cli/config_defaults.py in the image.
    "_config_version": 51,
    "model": {},
    "providers": {"openai-codex": {"stale_timeout_seconds": 1200}},
    "toolsets": ["hermes-cli"],
    "agent": {
        "max_turns": 90,
        "reasoning_effort": "medium",
        "gateway_timeout": 1800,
        "api_max_retries": 3,
        "tool_use_enforcement": "auto",
        "disabled_toolsets": ["browser", "web"],
    },
    "terminal": {
        "backend": "local",
        "timeout": 180,
        "env_passthrough": [],
        "persistent_shell": True,
        "auto_source_bashrc": True,
    },
    "context_file_max_chars": SOUL_MAX_CHARS,
    "context": {"engine": "compressor"},
    "compression": {
        "enabled": True,
        "threshold": 0.5,
        "target_ratio": 0.2,
        "protect_last_n": 20,
        "protect_first_n": 3,
    },
    "memory": {
        "memory_enabled": True,
        "user_profile_enabled": True,
        "provider": "",
        "nudge_interval": 10,
        "flush_min_turns": 6,
    },
    "skills": {"template_vars": True, "write_approval": False},
    "approvals": {
        "mode": "smart",
        "cron_mode": "deny",
        "timeout": 600,
        "destructive_slash_confirm": True,
    },
    "security": {
        "redact_secrets": True,
        "allow_lazy_installs": False,
        "allow_private_urls": False,
    },
    # Entries match approval-pattern descriptions, not command names. A category
    # label auto-approves a whole class of commands, so the list starts empty.
    "command_allowlist": [],
    "cron": {"wrap_response": False},
    "display": {
        "personality": "concise",
        "show_cost": False,
        "final_response_markdown": "strip",
        "platforms": {},
    },
    "logging": {"level": "INFO", "max_size_mb": 10, "backup_count": 3},
    "sessions": {"auto_prune": True, "retention_days": 60},
    # 60 s: the 10 s default timed out every platform plugin on a 1 GiB VM (archus, 2026).
    "plugins": {"enabled": [], "load_timeout_seconds": 60},
}


class Repo:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.project = read_yaml(self.root / "project.yaml")

    def agent_names(self):
        base = self.root / "agents"
        return sorted(p.name for p in base.iterdir() if (p / "agent.yaml").is_file()) if base.is_dir() else []

    def load_agent(self, name):
        raw = read_yaml(self.root / "agents" / name / "agent.yaml")
        role = raw.get("role")
        if role:
            preset = read_yaml(self.root / "presets" / "roles" / f"{role}.yaml")
            preset.pop("description", None)
            # Lists in a role (skills, secrets, limits) are a floor the agent adds to.
            raw = merge_role(preset, raw)
        raw.setdefault("name", name)
        if raw["name"] != name:
            fail(name, f"name {raw['name']!r} must match its folder agents/{name}/")
        return raw

    def load_task(self, agent, task):
        if "preset" not in task:
            return dict(task)
        path = self.root / "presets" / "tasks" / f"{task['preset']}.yaml"
        if not path.is_file():
            fail(agent, f"task {task.get('name')!r} uses unknown preset {task['preset']!r}")
        preset = read_yaml(path)
        preset.pop("description", None)
        merged = deep_merge(preset, {k: v for k, v in task.items() if k != "preset"})
        merged.setdefault("name", task["preset"])
        return merged


# Lists an agent can only add to: the role's safety floor. Playbooks are not here: an agent's
# playbooks replace the role's, so the setup form can edit them.
LIST_FLOORS = (("scope", "hardLimits"), ("scope", "writes"),
               ("access", "skills"), ("access", "plugins"), ("secrets",), ("optionalSecrets",))


def merge_role(role, agent):
    merged = deep_merge(role, agent)
    for path in LIST_FLOORS:
        base, over = role, agent
        for key in path:
            base = (base or {}).get(key) if isinstance(base, dict) else None
            over = (over or {}).get(key) if isinstance(over, dict) else None
        if isinstance(base, list) and isinstance(over, list):
            combined = list(base)
            for item in over:
                if item not in combined:
                    combined.append(item)
            target = merged
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = combined
    return merged


# ── Validation helpers ───────────────────────────────────────────────────────

def as_id_list(agent, values, what):
    out = []
    for v in values or []:
        s = str(v).strip()
        if not s:
            fail(agent, f"{what} has an empty entry")
        out.append(s)
    return out


def check_cron(agent, task_name, expr):
    fields = str(expr).split()
    if len(fields) != 5 or not all(CRON_FIELD_RE.match(f) for f in fields):
        fail(agent, f"task {task_name!r}: schedule {expr!r} is not a 5-field cron expression")
    if fields[1] == "0" or fields[1].startswith("0,") or fields[1].startswith("0-"):
        # Archus measured: hour 00 never dispatched on v0.21–0.22. Keep the warning
        # visible rather than failing, in case a later version fixes it.
        print(f"warning: agent {agent!r} task {task_name!r} runs in hour 00, "
              "which did not dispatch reliably on Hermes v0.21–0.22", file=sys.stderr)


def secret_spec(agent, entry, optional_default=False):
    if isinstance(entry, str):
        entry = {"key": entry}
    key = entry.get("key", "")
    if not ENV_KEY_RE.match(key):
        fail(agent, f"secret key {key!r} must be UPPER_SNAKE_CASE")
    if key in RESERVED_ENV:
        fail(agent, f"secret key {key!r} is scrubbed by Hermes; use another name (for example GH_PAT)")
    return {"key": key, "shared": bool(entry.get("shared", False)),
            "optional": bool(entry.get("optional", optional_default))}


def secret_id(project, agent, spec):
    backend = (project.get("deploy") or {}).get("secrets", {}).get("backend", "file")
    prefix = (project.get("deploy") or {}).get("secrets", {}).get("prefix", "")
    owner = "shared" if spec["shared"] else agent
    if backend == "aws-ssm":
        return f"{prefix.rstrip('/')}/{owner}/{spec['key']}"
    if backend == "gcp-secret-manager":
        return f"{prefix}{owner}-{kebab(spec['key'])}"
    if backend == "file":
        return f"{owner}:{spec['key']}"
    raise RenderError(f"project.yaml: unknown secrets backend {backend!r}")


# ── Render ───────────────────────────────────────────────────────────────────

def render_agent(repo, name):
    project = repo.project
    a = repo.load_agent(name)
    if not NAME_RE.match(name):
        fail(name, "name must be lowercase letters, digits and dashes, 2–31 characters")

    scope = a.get("scope") or {}
    access = a.get("access") or {}
    platforms = access.get("platforms") or {}
    posture = scope.get("posture", "read-only")
    if posture not in POSTURES:
        fail(name, f"scope.posture must be one of {POSTURES}")
    if not str(scope.get("mission", "")).strip():
        fail(name, "scope.mission is empty; say what this agent is for")
    writes = as_id_list(name, scope.get("writes"), "scope.writes")
    if posture == "scoped-write" and not writes:
        fail(name, "posture is scoped-write but scope.writes lists nothing; name each system and action it may write")
    if posture == "read-only" and writes:
        fail(name, "posture is read-only but scope.writes is set; change the posture to scoped-write")

    env = {}
    secrets = [secret_spec(name, s) for s in a.get("secrets") or []]
    secrets += [secret_spec(name, s, optional_default=True) for s in a.get("optionalSecrets") or []]
    secret_keys = {s["key"] for s in secrets}

    # Integrations: services the agent calls over HTTPS with its own token. Each one in
    # presets/integrations/ adds its secret, needs its settings in env, and is described in SOUL.md.
    integrations = []
    for iid in as_id_list(name, a.get("integrations"), "integrations"):
        path = repo.root / "presets" / "integrations" / f"{iid}.yaml"
        if not path.is_file():
            fail(name, f"integration {iid!r} is not in presets/integrations/")
        spec = read_yaml(path)
        spec["id"] = iid
        if spec.get("secret") and spec["secret"] not in secret_keys:
            secrets.append(secret_spec(name, spec["secret"]))
            secret_keys.add(spec["secret"])
        for f in spec.get("fields") or []:
            if not f.get("optional") and not str((a.get("env") or {}).get(f["env"], "")).strip():
                fail(name, f"integration {iid!r} needs {f['env']} in env ({f.get('label', '')})")
        integrations.append(spec)
    # Tools are read only unless the agent lists them here; each one adds a line to "What you may change".
    write_ids = as_id_list(name, a.get("writeIntegrations"), "writeIntegrations")
    for iid in write_ids:
        if iid not in [i["id"] for i in integrations]:
            fail(name, f"writeIntegrations lists {iid}, which is not in integrations")
        if next(i for i in integrations if i["id"] == iid).get("readOnly"):
            fail(name, f"writeIntegrations lists {iid}, which is read only")
    for spec in integrations:
        spec["write"] = spec["id"] in write_ids

    cfg = copy.deepcopy(BASE_CONFIG)
    model = deep_merge(project.get("model") or {}, a.get("model") or {})
    if not model.get("provider") or not model.get("default"):
        fail(name, "model.provider and model.default must be set in project.yaml or agent.yaml")
    cfg["model"] = {"default": model["default"], "provider": model["provider"]}
    if model.get("contextLength"):
        cfg["model"]["context_length"] = int(model["contextLength"])
    if model.get("baseUrl"):
        cfg["model"]["base_url"] = model["baseUrl"]
    if model.get("reasoningEffort"):
        cfg["agent"]["reasoning_effort"] = model["reasoningEffort"]

    enable = set(access.get("enableToolsets") or [])
    cfg["agent"]["disabled_toolsets"] = [t for t in cfg["agent"]["disabled_toolsets"] if t not in enable]
    cfg["command_allowlist"] = as_id_list(name, access.get("approvalAllowlist"), "access.approvalAllowlist")
    if access.get("cronAutonomy"):
        cfg["approvals"]["cron_mode"] = "allow"
    cfg["memory"]["provider"] = "" if (a.get("memory") or {}).get("provider", "builtin") == "builtin" else a["memory"]["provider"]

    surfaces = []
    home = None
    forced_plugins = []
    peers = []
    for plat, pcfg in platforms.items():
        if plat not in PLATFORMS:
            fail(name, f"unknown platform {plat!r}; supported: {PLATFORMS}")
        if not (pcfg or {}).get("enabled"):
            continue
        surfaces.append(plat)
        users = as_id_list(name, pcfg.get("allowedUsers"), f"{plat}.allowedUsers")
        admins = as_id_list(name, pcfg.get("adminUsers") or users[:1], f"{plat}.adminUsers")
        # No admin means nobody may run admin slash commands. An empty list would let everyone.
        admin_gate = admins or [NO_ADMIN]
        if plat == "slack":
            need = {"SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"} - secret_keys
            if need:
                fail(name, f"slack is enabled; add {sorted(need)} to secrets")
            # Peers: the bot users of other agents that may hand this one work. Each is let in
            # by id; every other bot stays out.
            for peer in pcfg.get("peers") or []:
                pid = str(peer.get("id") if isinstance(peer, dict) else peer).strip()
                if not SLACK_ID_RE.match(pid):
                    fail(name, f"slack.peers: {pid!r} is not a Slack bot user id (U…)")
                peers.append((pid, str(peer.get("name", pid)) if isinstance(peer, dict) else pid))
            if users:
                env["SLACK_ALLOWED_USERS"] = ",".join(users + [pid for pid, _ in peers])
            else:
                # Default: full members of this workspace. Hermes admits everyone; the plugin
                # then drops guests and people from other organisations, and fails closed.
                env["SLACK_ALLOW_ALL_USERS"] = "true"
                forced_plugins.append("slack-members-only")
                if peers:
                    env["SLACK_PEER_BOTS"] = ",".join(pid for pid, _ in peers)
            channels = as_id_list(name, pcfg.get("allowedChannels"), "slack.allowedChannels")
            free = as_id_list(name, pcfg.get("freeResponseChannels"), "slack.freeResponseChannels")
            cfg["slack"] = {
                "require_mention": True,
                # require_mention alone is bypassed inside threads the agent is already in.
                "strict_mention": True,
                "free_response_channels": ",".join(free),
                # Slash commands are ungated unless every scope names its admins.
                "allow_admin_from": list(admin_gate),
                "group_allow_admin_from": list(admin_gate),
                "user_allowed_commands": list(pcfg.get("userCommands", ["help", "new"])),
                "group_user_allowed_commands": list(pcfg.get("userCommands", ["help", "new"])),
            }
            if channels:
                cfg["slack"]["allowed_channels"] = channels
            extra = {"reply_in_thread": True}
            if peers:
                extra["allow_bots"] = "mentions"
            if peers:
                # A peer's reply to this agent's brief must reach it; the default guard drops it.
                cfg.setdefault("gateway", {})["bot_loop_guard"] = {"bot_replies_expect_reply": True}
            cfg.setdefault("platforms", {})["slack"] = {"extra": extra}
            cfg["display"]["platforms"]["slack"] = {"tool_progress": "off"}
        if plat == "telegram":
            if "TELEGRAM_BOT_TOKEN" not in secret_keys:
                fail(name, "telegram is enabled; add TELEGRAM_BOT_TOKEN to secrets")
            chats = as_id_list(name, pcfg.get("allowedChats"), "telegram.allowedChats")
            if users:
                env["TELEGRAM_ALLOWED_USERS"] = ",".join(users)
            else:
                # Default: anyone in the agent's own groups, nobody in a direct message.
                groups = chats or ([str(pcfg["homeChannel"])] if pcfg.get("homeChannel") else [])
                if not groups:
                    fail(name, "telegram has no allowedUsers and no group (homeChannel or allowedChats); refusing to render an agent anyone could message")
                env["TELEGRAM_GROUP_ALLOWED_CHATS"] = ",".join(groups)
                chats = groups
            # require_mention sits at the top-level telegram block; extra: is not read there.
            cfg["telegram"] = {
                "require_mention": True, "reactions": False,
                # Slash commands are ungated unless every scope names its admins, as on Slack.
                "allow_admin_from": list(admin_gate), "group_allow_admin_from": list(admin_gate),
                "user_allowed_commands": list(pcfg.get("userCommands", ["help", "new"])),
                "group_user_allowed_commands": list(pcfg.get("userCommands", ["help", "new"])),
            }
            if chats:
                cfg["telegram"]["allowed_chats"] = ",".join(chats)
            cfg["display"]["platforms"]["telegram"] = {"tool_progress": "off"}
        if pcfg.get("homeChannel"):
            hc = str(pcfg["homeChannel"])
            cfg.setdefault("platforms", {}).setdefault(plat, {})["home_channel"] = {"platform": plat, "chat_id": hc}
            # The v0.22 cron home delivery reads this env var, not the yaml key.
            env[f"{plat.upper()}_HOME_CHANNEL"] = hc
            if home is None or pcfg.get("home"):
                home = f"{plat}:{hc}"
    if not surfaces and not a.get("tasks"):
        fail(name, "the agent has no chat surface and no tasks, so nothing can ever reach it")

    skills = as_id_list(name, access.get("skills"), "access.skills")
    # Services are called through service-api, which adds each credential itself. An integration
    # may bring its own skill too (Sentry brings sentry-query).
    for extra in (["service-api"] if integrations else []) + [s for i in integrations for s in i.get("skills") or []]:
        if extra not in skills:
            skills.append(extra)
    for s in skills:
        if not (repo.root / "skills" / s / "SKILL.md").is_file():
            fail(name, f"skill {s!r} is not in skills/")
    plugins = as_id_list(name, access.get("plugins"), "access.plugins")
    for p in plugins:
        if not (repo.root / "plugins" / p / "plugin.yaml").is_file():
            fail(name, f"plugin {p!r} is not in plugins/")
    for p in forced_plugins:
        if p not in plugins:
            plugins.append(p)
    cfg["plugins"]["enabled"] = plugins

    # Tasks → jobs.json
    jobs = []
    scripts = set()
    seen = set()
    failure_deliver = a.get("failureDeliver") or home
    for raw_task in a.get("tasks") or []:
        t = repo.load_task(name, raw_task)
        tname = t.get("name", "")
        if not NAME_RE.match(tname):
            fail(name, f"task name {tname!r} must be lowercase letters, digits and dashes")
        if tname in seen:
            fail(name, f"task {tname!r} is declared twice")
        seen.add(tname)
        check_cron(name, tname, t.get("schedule", ""))
        deliver = t.get("deliver", "home")
        if deliver == "home":
            if not home:
                fail(name, f"task {tname!r} delivers to home, but no platform sets homeChannel")
            deliver = home
        tskills = as_id_list(name, t.get("skills"), f"task {tname}.skills")
        for s in tskills:
            if s not in skills:
                fail(name, f"task {tname!r} uses skill {s!r}; add it to access.skills")
        for s in t.get("requiresSecrets") or []:
            if s not in secret_keys:
                fail(name, f"task {tname!r} needs secret {s}; add it to secrets")
        no_agent = bool(t.get("noAgent", False))
        prompt = str(t.get("prompt", "")).strip()
        if "{{guidance}}" in prompt:
            # A preset with {{guidance}} takes the team's own words for what to watch.
            guidance = str(t.get("guidance", "")).strip()
            if not guidance:
                fail(name, f"task {tname!r} needs guidance: say what it should watch")
            prompt = prompt.replace("{{guidance}}", guidance)
        if not no_agent and not prompt:
            fail(name, f"task {tname!r} has no prompt")
        # A scheduled run sees only the skills attached to it, so an agent-run task gets every
        # skill the agent has: the team's own words in its guidance may name any of them.
        job_skills = tskills if no_agent else tskills + [s for s in skills if s not in tskills]
        job = {
            "id": f"{name}-{tname}",
            "name": tname,
            "prompt": prompt,
            "skills": job_skills,
            "schedule": {"kind": "cron", "expr": t["schedule"], "display": t["schedule"]},
            "enabled": t.get("enabled", True) is not False,
            "deliver": deliver,
        }
        if failure_deliver:
            job["failure_deliver"] = failure_deliver
        if t.get("script"):
            script = t["script"]
            if not (repo.root / "scripts" / script).is_file():
                fail(name, f"task {tname!r} script {script!r} is not in scripts/")
            scripts.add(script)
            job["script"] = script
        if no_agent:
            if not t.get("script"):
                fail(name, f"task {tname!r} is noAgent but has no script")
            job["no_agent"] = True
        for key, out in (("model", "model"), ("provider", "provider")):
            if t.get(key):
                job[out] = t[key]
        jobs.append(job)

    # Helper scripts every agent gets: wrappers source env-fallback.sh, and daily_audit.sh
    # runs the three health checks.
    scripts.update(s for s in ("env-fallback.sh", "context_file_check.py", "cron_health_check.py",
                               "ledger_maintenance.sh") if (repo.root / "scripts" / s).is_file())

    # Environment
    tz = project.get("timezone", "UTC")
    # Schedules are in the project's timezone: Hermes reads cron in config.yaml's timezone,
    # and falls back to the container's local time without it.
    cfg["timezone"] = tz
    env["TZ"] = tz
    env["AGENT_TIMEZONE"] = tz
    env["HERMES_SKIP_CONFIG_MIGRATION"] = "1"  # config.yaml is read-only; skip the boot rewrite
    owner = (project.get("owner") or {}).get("mention", "")
    if owner:
        env["AGENT_OWNER_MENTION"] = owner
    org = (project.get("github") or {}).get("org")
    if org:
        env["GITHUB_ORG"] = org
    # Commit author for dev-workspace. .invalid is reserved, so the address never links the
    # commits to a real GitHub account; the token's machine account still does the pushing.
    env["AGENT_GIT_NAME"] = str(a.get("displayName") or name)
    env["AGENT_GIT_EMAIL"] = f"{name}@{project.get('project', 'agents')}-agents.invalid"
    for k, v in (a.get("env") or {}).items():
        if not ENV_KEY_RE.match(k):
            fail(name, f"env key {k!r} must be UPPER_SNAKE_CASE")
        if k in secret_keys:
            fail(name, f"{k} is both a secret and a plain env var")
        if k in env or GATE_ENV_RE.search(k):
            fail(name, f"env key {k} is set by the renderer or opens access; use access.platforms or project.yaml")
        if "\n" in str(v) or "\r" in str(v):
            fail(name, f"env value for {k} contains a line break")
        env[k] = str(v)

    soul = render_soul(repo, a, surfaces, skills, writes, integrations, peers)
    if len(soul) > SOUL_MAX_CHARS:
        fail(name, f"SOUL.md is {len(soul)} characters; over {SOUL_MAX_CHARS} Hermes drops the middle, where the limits sit")

    res = a.get("resources") or {}
    image = (project.get("image") or {}).get("name", DEFAULT_IMAGE)
    run = {
        "name": name,
        "container": f"hermes-{name}",
        "image": image,
        "memory": str(res.get("memory", "768m")),
        "cpus": str(res.get("cpus", "1.0")),
    }

    return {
        "config.yaml": "# Rendered by runtime/render.py from agents/%s/agent.yaml. Do not edit.\n" % name + dump_yaml(cfg),
        "SOUL.md": soul,
        "jobs.json": json.dumps({"jobs": jobs}, indent=2, ensure_ascii=False) + "\n",
        **({"services.json": json.dumps(service_config(integrations, a.get("env") or {}), indent=2) + "\n"} if integrations else {}),
        "env": "".join(f"{k}={v}\n" for k, v in sorted(env.items())),
        "secrets.tsv": "".join(
            f"{s['key']}\t{secret_id(project, name, s)}\t{'optional' if s['optional'] else 'required'}\n"
            for s in secrets),
        "run.json": json.dumps(run, indent=2) + "\n",
    }, {"skills": skills, "scripts": sorted(scripts), "plugins": plugins}


def render_soul(repo, a, surfaces, skills, writes, integrations=(), peers=()):
    """SOUL.md in the layout of Hermes' own role template: who you are, what you do, how you
    work, your tools, what you may change, your rules, then how you write."""
    scope = a.get("scope") or {}
    name = a.get("displayName") or a["name"]
    mission = str(scope["mission"]).strip()
    lines = [f"# {name}", ""]
    if not mission.lower().startswith("you are"):
        lines += [f"You are **{name}**.", ""]
    if a.get("description"):
        lines += [f"_{a['description'].strip()}_", ""]
    lines += ["## What you do", "", mission]
    playbooks = scope.get("playbooks")
    if playbooks:
        # A role may write How you work as Markdown with its own headings; a list becomes bullets.
        body = [str(playbooks).strip()] if isinstance(playbooks, str) else [f"- {x}" for x in playbooks]
        lines += ["", "## How you work", ""] + body
    if surfaces or skills or integrations:
        lines += ["", "## Tools and skills available", ""]
        if surfaces:
            lines.append(f"- **Chat:** {', '.join(surfaces)}")
        if skills:
            lines.append(f"- **Skills loaded:** {', '.join(skills)}")
        if peers:
            lines.append("- **Agents you can hand work to:** " + ", ".join(f"{n} (<@{i}>)" for i, n in peers))
    if integrations:
        lines += ["", "Call these services only with `service-api <service> <METHOD> <path> [curl options]`.",
                  "It adds the credential, so never put a token in a command. Reading is always allowed;",
                  'change something only as "What you may change" allows.', ""]
        for i in integrations:
            note = f" {i['notes'].strip()}" if i.get("notes") else ""
            access = "read and write" if i.get("write") else "read only"
            if i.get("changesThrough") in skills:
                access = f"read; change code only through `{i['changesThrough']}`"
            lines.append(f"- **{i['title']}** ({access}): `service-api {i['id']} <METHOD> <path>`. API reference: {i['docs']}.{note}")
    writes = list(writes) + [f"Create and update data in {i['title']} through its API." for i in integrations if i.get("write")]
    lines += ["", "## What you may change", "", f"**Posture:** {scope.get('posture', 'read-only')}."]
    if writes:
        lines += ["", "These are the only changes you may make outside chat. Everything else is read-only.", ""]
        lines += [f"- {w}" for w in writes]
    else:
        lines += ["", "You change nothing outside chat. You read, and you answer in chat."]
    # A role or agent that writes its own guardrails replaces the defaults; an agent's extra
    # hardLimits still apply, after that text.
    own = str(scope.get("guardrails") or "").strip()
    extra = "\n".join(f"- {x}" for x in scope.get("hardLimits") or [])
    guardrails = ("\n\n".join(p for p in (own, extra) if p)) if own else default_guardrails(repo.root, scope.get("hardLimits"))
    lines += ["", "## Guardrails", "", guardrails]
    if scope.get("notes"):
        lines += ["", str(scope["notes"]).strip()]
    style = str(scope.get("style", "")).strip() or soul_text(repo.root, "comms.md").split("\n", 1)[1].strip()
    lines += ["", "## Communication style", "", style]
    return "\n".join(lines).rstrip() + "\n"


def service_config(integrations, env):
    """services.json for the service-api wrapper: each service's base URL, credential and access.
    {FIELD} in a manifest is filled from the agent's env; a query value left empty is dropped."""
    fill = lambda v: re.sub(r"\{([A-Z][A-Z0-9_]*)\}", lambda m: str(env.get(m.group(1), "")), str(v))
    out = {}
    for i in integrations:
        req = i.get("request") or {}
        auth = {k: ([fill(x) for x in v] if isinstance(v, list) else v) for k, v in (req.get("auth") or {}).items()}
        query = {k: fill(v) for k, v in (req.get("query") or {}).items() if fill(v)}
        out[i["id"]] = {"base": fill(req["base"]).rstrip("/"), "auth": auth, "headers": req.get("headers") or {},
                        **({"query": query} if query else {}), "graphql": bool(req.get("graphql")), "write": bool(i.get("write"))}
    return out


def soul_text(root, part):
    return re.sub(r"<!--.*?-->", "", (Path(root) / "soul" / part).read_text(encoding="utf-8"), flags=re.S).strip()


def default_guardrails(root, limits=()):
    """An agent's guardrails when neither its role nor its agent.yaml writes them: soul/guardrails.md,
    with the agent's hardLimits under Role-specific restrictions, or without that section if it has none."""
    text = soul_text(root, "guardrails.md")
    bullets = "\n".join(f"- {x}" for x in limits or [])
    section = f"\n### Role-specific restrictions\n\n{bullets}\n" if bullets else ""
    return ROLE_RESTRICTIONS_RE.sub(lambda _: section, text).strip()


def write_agent(repo, name, out_root):
    files, assets = render_agent(repo, name)
    out = Path(out_root) / name
    if out.exists():
        shutil.rmtree(out)
    (out / "files").mkdir(parents=True)
    for fname, text in files.items():
        (out / fname).write_text(text, encoding="utf-8")
    os.chmod(out / "env", 0o600)
    for s in assets["skills"]:
        shutil.copytree(repo.root / "skills" / s, out / "files" / "skills" / "shared" / s,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests"))
    # service-api reads its services from its own folder.
    if (out / "services.json").is_file():
        shutil.move(out / "services.json", out / "files" / "skills" / "shared" / "service-api" / "services.json")
    for s in assets["scripts"]:
        (out / "files" / "scripts").mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo.root / "scripts" / s, out / "files" / "scripts" / s)
    for p in assets["plugins"]:
        shutil.copytree(repo.root / "plugins" / p, out / "files" / "plugins" / p,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (out / "checksum").write_text(tree_hash(out) + "\n")
    (out / "jobs.checksum").write_text(hashlib.sha256((out / "jobs.json").read_bytes()).hexdigest() + "\n")
    return out


def tree_hash(path):
    h = hashlib.sha256()
    for p in sorted(Path(path).rglob("*")):
        if p.is_file() and p.name not in ("checksum", "jobs.checksum"):
            h.update(str(p.relative_to(path)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("agents", nargs="*", help="agent names (default: every agent under agents/)")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--out", default=None, help="output directory (default: <repo>/.rendered)")
    ap.add_argument("--check", action="store_true", help="validate only; write nothing")
    args = ap.parse_args(argv)

    try:
        repo = Repo(args.repo)
        names = args.agents or repo.agent_names()
        if not names:
            # Not an error: a host with no declared agents stops every agent it runs.
            print("no agents under agents/; nothing to render", file=sys.stderr)
        out_root = Path(args.out or (repo.root / ".rendered"))
        for name in names:
            if args.check:
                render_agent(repo, name)
                print(f"ok {name}")
            else:
                print(f"rendered {name} -> {write_agent(repo, name, out_root)}")
    except RenderError as e:
        print(f"render failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
