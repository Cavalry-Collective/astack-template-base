#!/usr/bin/env python3
"""Turn the setup form's answers into repo files.

The form is `/astack:start` in the agent-stack plugin. It runs the commands below.

  apply.py catalog                 print what the form can offer (roles, tasks, modes) as JSON
  apply.py detect                  print what this machine already knows (AWS profiles, gcloud, git remote)
  apply.py apply <choice.json>     write project.yaml, agents/*/agent.yaml and the tfvars;
                                   delete the deployment modes that were not chosen
  apply.py github                  print the GitHub CLI account and its organisations as JSON
  apply.py repos <owner>           print an owner's repos, most recently pushed first, as JSON
  apply.py secrets                 print the secrets every agent needs and how to set each

Adoption is deletion: after `apply`, the repo holds only the deployment mode in use.
Presets, skills and plugins stay, so more agents can be added later.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
# The answers' shape. The setup form lives in the agent-stack plugin
# (`/astack:start`), so it and this file can be different releases. The form
# reads `schema` from `catalog` and stamps it on the answers; `apply` refuses
# answers of any other shape.
SCHEMA = 1
sys.path.insert(0, str(ROOT / "runtime"))
import render  # noqa: E402  (shares the YAML loader and validation)

# Monthly cost estimates in US$ (730 hours), list prices in December 2026: AWS eu-central-1,
# GCP asia-southeast1. Spot prices move; the form shows these as estimates.
MODES = {
    "aws-docker": {
        "title": "AWS",
        "subtitle": "One Graviton VM running Docker",
        "features": ["No inbound ports", "Session Manager access", "Secrets in SSM Parameter Store"],
        "secrets": "aws-ssm",
        "sizes": ["t4g.micro", "t4g.small", "t4g.medium"],
        "default_size": "t4g.small",
        "bom": {
            "machine": {"t4g.micro": {"spot": 2.30, "onDemand": 7.01},
                        "t4g.small": {"spot": 4.60, "onDemand": 14.02},
                        "t4g.medium": {"spot": 9.20, "onDemand": 28.03}},
            "fixed": [["Disk, 30 GB gp3", 2.86], ["Public IPv4 address", 3.65],
                      ["Daily snapshots, 7 kept", 1.00], ["SSM Parameter Store, standard", 0.00]],
        },
    },
    "gcp-docker": {
        "title": "GCP",
        "subtitle": "One e2 VM running Docker",
        "features": ["No external IP", "IAP SSH", "Secrets in Secret Manager", "Restarts 2 minutes after preemption"],
        "secrets": "gcp-secret-manager",
        "sizes": ["e2-micro", "e2-small", "e2-medium"],
        "default_size": "e2-small",
        "bom": {
            "machine": {"e2-micro": {"spot": 1.90, "onDemand": 6.13},
                        "e2-small": {"spot": 3.70, "onDemand": 12.26},
                        "e2-medium": {"spot": 7.40, "onDemand": 24.53}},
            "fixed": [["Disk, 30 GB balanced", 3.30], ["Cloud NAT", 1.50],
                      ["Secret Manager, ~6 secrets", 0.40], ["Scheduler and Workflows", 0.00]],
        },
    },
}

MODELS = [
    {"provider": "openai-codex", "default": "gpt-6.1-sol", "contextLength": 272000,
     "label": "OpenAI Codex (ChatGPT sign-in, no API key)"},
]


def cmd_catalog():
    roles = []
    for p in sorted((ROOT / "presets" / "roles").glob("*.yaml")):
        d = render.read_yaml(p)
        roles.append({
            "id": p.stem,
            "description": (d.get("description") or "").strip(),
            "mission": (d.get("scope") or {}).get("mission", "").strip(),
            "posture": (d.get("scope") or {}).get("posture", "read-only"),
            "writes": (d.get("scope") or {}).get("writes", []),
            "hardLimits": (d.get("scope") or {}).get("hardLimits", []),
            # The Guardrails tab starts from this text; an edited copy is saved as scope.guardrails.
            "guardrails": str((d.get("scope") or {}).get("guardrails") or "").strip()
                          or render.default_guardrails(ROOT, (d.get("scope") or {}).get("hardLimits", [])),
            # A role may write its own communication style; otherwise soul/comms.md applies.
            "style": str((d.get("scope") or {}).get("style") or "").strip(),
            "playbooks": (d.get("scope") or {}).get("playbooks", []),
            "skills": (d.get("access") or {}).get("skills", []),
            "secrets": [s if isinstance(s, str) else s.get("key") for s in d.get("secrets") or []],
        })
    tasks = []
    for p in sorted((ROOT / "presets" / "tasks").glob("*.yaml")):
        d = render.read_yaml(p)
        tasks.append({
            "id": p.stem,
            "description": (d.get("description") or "").strip(),
            "schedule": d.get("schedule", ""),
            "noAgent": bool(d.get("noAgent")),
            "skills": d.get("skills", []),
            "requiresSecrets": d.get("requiresSecrets", []),
            "guidance": str(d.get("guidance", "")).strip(),
            "prompt": str(d.get("prompt", "")).strip(),
        })
    modes = [{"id": k, **v} for k, v in MODES.items() if (ROOT / "deploy" / k).is_dir()]
    comms = re.sub(r"<!--.*?-->\s*", "", (ROOT / "soul" / "comms.md").read_text(), flags=re.S).strip()
    style = "\n".join(l for l in comms.splitlines() if not l.startswith("#")).strip()
    integrations = []
    for p in sorted((ROOT / "presets" / "integrations").glob("*.yaml")):
        d = render.read_yaml(p)
        integrations.append({"id": p.stem, **{k: d.get(k) for k in (
            "title", "description", "docs", "skills", "changesThrough", "secret", "secretHelp", "notes", "readOnly")}, "fields": d.get("fields") or []})
    # The Custom role's starting text, placeholders and all; the form asks for every <…> part.
    custom = {"mission": render.soul_text(ROOT, "mission.md"), "playbooks": render.soul_text(ROOT, "how-you-work.md"),
              "guardrails": render.soul_text(ROOT, "guardrails.md")}
    print(json.dumps({"schema": SCHEMA, "roles": roles, "custom": custom, "tasks": tasks, "modes": modes, "models": MODELS,
                      "style": style, "integrations": integrations}, indent=2))


def slug(s):
    return re.sub(r"[^a-z0-9-]+", "-", str(s).lower()).strip("-")


def split_ids(v):
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [x.strip() for x in re.split(r"[,\s]+", str(v or "")) if x.strip()]


def cmd_apply(choice_path):
    c = json.loads(Path(choice_path).read_text())
    if c.get("schema", SCHEMA) != SCHEMA:
        sys.exit(f"these answers have schema {c.get('schema')!r}; this template reads schema {SCHEMA}. "
                 "Update the agent-stack plugin or this repo so they match.")
    proj = c["project"]
    dep = c["deploy"]
    mode = dep["mode"]
    if mode not in MODES:
        sys.exit(f"unknown deployment mode {mode!r}")
    name = slug(proj["name"])
    # The host is "<name>-agents"; GCP needs it within 20 characters, AWS within 31.
    if not re.match(r"^[a-z][a-z0-9-]{1,12}$", name):
        sys.exit(f"project name {name!r} must start with a letter and be at most 13 characters")
    backend = MODES[mode]["secrets"]
    prefix = f"/{name}-agents" if backend == "aws-ssm" else f"{name}-agents-"

    tz = proj.get("timezone") or "UTC"
    try:
        ZoneInfo(tz)
    except Exception:
        sys.exit(f"timezone {tz!r} is not an IANA timezone such as Asia/Singapore")
    project = {
        "project": name,
        # Schedules run in this timezone (render.py sets it in each config.yaml).
        "timezone": tz,
        # The first admin, tagged by the daily audit when a task is stuck.
        "owner": {"mention": proj.get("ownerMention", "")},
        "github": {"org": proj.get("githubOrg", "")},
        "model": {k: v for k, v in (c.get("model") or MODELS[0]).items() if k != "label"},
        "deploy": {"mode": mode, "secrets": {"backend": backend, "prefix": prefix},
                   # Where `apply.py secrets` sends values: the account the form chose.
                   **({"region": dep["region"]} if dep.get("region") else {}),
                   **({"awsProfile": dep["awsProfile"]} if backend == "aws-ssm" and dep.get("awsProfile") else {}),
                   **({"gcpProject": dep["gcpProject"]} if backend == "gcp-secret-manager" and dep.get("gcpProject") else {})},
    }
    write_yaml(ROOT / "project.yaml", project,
               "Project-wide settings. Agents inherit model, timezone and owner from here.")

    for a in c["agents"]:
        aname = slug(a["name"])
        # One block per chat platform. Older answers name a single platform at the top level.
        chats = a.get("chats") or {a.get("platform", "slack"): a}
        platforms = {}
        for plat, ch in chats.items():
            users = split_ids(ch.get("allowedUsers"))
            # No allowedUsers means the platform default: Slack workspace members, or the Telegram home group.
            platforms[plat] = {k: v for k, v in {
                "enabled": True,
                "allowedUsers": users,
                "adminUsers": split_ids(ch.get("adminUsers")) or users[:1],
                "homeChannel": ch.get("homeChannel", ""),
                "freeResponseChannels": split_ids(ch.get("freeResponseChannels")) if plat == "slack" else [],
            }.items() if v}
        agent = {
            "name": aname,
            "displayName": a.get("displayName") or aname,
            "description": a.get("description", ""),
            "role": a.get("role") or None,
            "scope": {"mission": a["mission"].strip()} if (a.get("mission") or "").strip() else {},
            "access": {"platforms": platforms},
            "secrets": [s for plat in platforms
                        for s in (["SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"] if plat == "slack" else ["TELEGRAM_BOT_TOKEN"])],
            "env": {k: v for k, v in (a.get("env") or {}).items() if v},
            # Tools step: the services this agent may call, from presets/integrations/.
            **({"integrations": list(a["integrations"])} if a.get("integrations") else {}),
            # Tools set to "Read + write" in the form; the rest stay read only.
            **({"writeIntegrations": w} if (w := [x for x in a.get("writeIntegrations") or [] if x in (a.get("integrations") or [])]) else {}),
            "tasks": [{"preset": t["preset"], **({"schedule": t["schedule"]} if t.get("schedule") else {}),
                       **({"guidance": t["guidance"].strip()} if (t.get("guidance") or "").strip() else {}),
                       # Instructions edited in the form replace the preset's prompt.
                       **({"prompt": t["prompt"].strip()} if (t.get("prompt") or "").strip() else {})}
                      for t in a.get("tasks", [])]
                     # Custom jobs: the user's own name, schedule and prompt.
                     + [{"name": j["name"].strip(), "schedule": j["schedule"].strip(), "prompt": j["prompt"].strip()}
                        for j in a.get("customJobs", [])],
        }
        # A preset task's skills (triage needs the issue ledger) join the role's, so a Custom agent
        # with a preset task still renders. Written out, so the agent file shows what it can use.
        role_skills = []
        if agent["role"]:
            role_skills = ((render.read_yaml(ROOT / "presets" / "roles" / f"{agent['role']}.yaml").get("access") or {}).get("skills") or [])
        needed = [sk for t in a.get("tasks", []) for sk in (render.read_yaml(ROOT / "presets" / "tasks" / f"{t['preset']}.yaml").get("skills") or [])]
        extra = [sk for sk in dict.fromkeys(needed) if sk not in role_skills]
        if extra:
            agent["access"]["skills"] = extra
        if not agent["role"]:
            del agent["role"]
            agent["scope"]["posture"] = "read-only"
        if not agent["scope"]:
            del agent["scope"]
        if (a.get("guardrails") or "").strip():
            # Edited on the Guardrails tab; replaces the role's limits and soul/'s defaults.
            agent.setdefault("scope", {})["guardrails"] = a["guardrails"].strip()
        if (a.get("playbooks") or "").strip():
            # Edited in the form's Instructions panel; replaces the role's playbooks. A role that
            # writes How you work as Markdown keeps it as one text; a list role gets one item a line.
            role_doc = render.read_yaml(ROOT / "presets" / "roles" / f"{a['role']}.yaml") if a.get("role") and a["role"] != "custom" else {}
            text_role = not role_doc or isinstance((role_doc.get("scope") or {}).get("playbooks"), str)
            agent.setdefault("scope", {})["playbooks"] = a["playbooks"].strip() if text_role else split_lines(a["playbooks"])
        if (a.get("style") or "").strip():
            # Edited on the Instructions step; replaces soul/comms.md for this agent.
            agent.setdefault("scope", {})["style"] = a["style"].strip()
        write_yaml(ROOT / "agents" / aname / "agent.yaml", agent,
                   f"Agent {aname}. Edit, commit and push; the host redeploys it within 5 minutes.")

    tfvars = tfvars_for(mode, name, dep, prefix)
    (ROOT / "deploy" / mode / "terraform.tfvars").write_text(tfvars)

    for other in MODES:
        if other != mode and (ROOT / "deploy" / other).is_dir():
            shutil.rmtree(ROOT / "deploy" / other)
            print(f"removed deploy/{other} (not chosen)")

    rc = render.main(["--check", "--repo", str(ROOT)])
    if rc:
        sys.exit("the answers do not render yet; fix agents/*/agent.yaml and run setup/apply.py secrets")
    cmd_secrets()


def split_lines(v):
    if isinstance(v, list):
        return [x for x in v if x]
    return [x.strip("-• ").strip() for x in str(v).splitlines() if x.strip()]


def tfvars_for(mode, name, dep, prefix):
    size = dep.get("instanceType") or MODES[mode]["default_size"]
    lines = [f'name           = "{name}-agents"']
    if mode == "aws-docker":
        lines += [f'region         = "{dep.get("region", "eu-central-1")}"']
        if dep.get("awsProfile"):
            lines += [f'aws_profile    = "{dep["awsProfile"]}"']
        lines += [f'instance_type  = "{size}"', f'use_spot       = {str(dep.get("spot", True)).lower()}',
                  f'repo_url       = "{dep.get("repoUrl", "")}"', f'secrets_prefix = "{prefix}"',
                  f'monthly_budget_usd = {int(dep.get("budgetUsd") or 20)}',
                  f'budget_email   = "{dep.get("budgetEmail", "")}"']
    else:
        names = sorted({sid for _, sid, _ in all_secrets() if not sid.startswith(prefix + "shared-repo")})
        lines += [f'project        = "{dep.get("gcpProject", "")}"', f'region         = "{dep.get("region", "asia-southeast1")}"',
                  f'zone           = "{dep.get("zone", "asia-southeast1-a")}"', f'machine_type   = "{size}"',
                  f'use_spot       = {str(dep.get("spot", True)).lower()}', f'repo_url       = "{dep.get("repoUrl", "")}"',
                  f'secrets_prefix = "{prefix}"', "secret_names   = " + json.dumps(names)]
    return "# Written by setup/apply.py. Holds no secrets.\n" + "\n".join(lines) + "\n"


def all_secrets():
    repo = render.Repo(ROOT)
    out = []
    for n in repo.agent_names():
        files, _ = render.render_agent(repo, n)
        for line in files["secrets.tsv"].splitlines():
            key, sid, need = line.split("\t")
            out.append((key, sid, need))
    return out


def cmd_secrets():
    repo = render.Repo(ROOT)
    dep = repo.project.get("deploy") or {}
    backend = dep.get("secrets", {}).get("backend")
    prefix = dep.get("secrets", {}).get("prefix", "")
    rows = sorted(set(all_secrets()))
    deploy_key = f"{prefix}/shared/REPO_DEPLOY_KEY" if backend == "aws-ssm" else f"{prefix}shared-repo-deploy-key"
    rows.append(("REPO_DEPLOY_KEY", deploy_key, "required"))
    # Integrations say where their token comes from.
    helps = {d.get("secret"): d.get("secretHelp") for d in (render.read_yaml(p) for p in
             sorted((ROOT / "presets" / "integrations").glob("*.yaml"))) if d.get("secret") and d.get("secretHelp")}
    # Each command reads the value from a hidden prompt and passes it on stdin, so it is never
    # on the screen, in shell history or in the process list.
    ask = "read -rsp 'Value: ' V && echo && printf %s \"$V\" |"
    target = ""
    if backend == "aws-ssm":
        target = "".join(f" --{flag} {dep[key]}" for flag, key in (("profile", "awsProfile"), ("region", "region")) if dep.get(key))
    elif backend == "gcp-secret-manager" and dep.get("gcpProject"):
        target = f" --project {dep['gcpProject']}"
    print("\nSecrets to set (values never go in git). Run each command and paste the value:\n")
    if backend == "gcp-secret-manager":
        print("  On GCP each secret must exist first. If one below is new, run `terraform apply` in")
        print("  deploy/gcp-docker first: it creates the secrets listed in secret_names.\n")
    for key, sid, need in rows:
        if backend == "aws-ssm":
            cmd = f"{ask} aws ssm put-parameter{target} --type SecureString --overwrite --name '{sid}' --value file:///dev/stdin"
        elif backend == "gcp-secret-manager":
            cmd = f"{ask} gcloud secrets versions add {sid}{target} --data-file=-"
        else:
            cmd = f"echo '{key}=...' >> secrets/{sid.split(':')[0]}.env"
        print(f"  {key:<22} {need:<9} {cmd}")
        if key in helps:
            print(f"  {'':<22} {'':<9} where to get it: {helps[key]}")


def write_yaml(path, data, comment):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {comment}\n" + render.dump_yaml(data))
    print(f"wrote {path.relative_to(ROOT)}")


def git_remote_info():
    """The repo's origin as an SSH URL the host can pull over port 443, plus its GitHub org and name."""
    try:
        url = subprocess.run(["git", "-C", str(ROOT), "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return {}
    m = re.search(r"github\.com[:/]+(?:443/)?([^/]+)/([^/]+?)(?:\.git)?$", url)
    if not m:
        return {"repoUrl": url} if url else {}
    org, repo = m.groups()
    return {"repoUrl": f"ssh://git@ssh.github.com:443/{org}/{repo}.git", "githubOrg": org, "repo": repo}


def aws_profiles():
    """Profiles and their regions from ~/.aws/config. Reads the file only: no network, no sign-in."""
    import configparser
    path = Path(os.environ.get("AWS_CONFIG_FILE", Path.home() / ".aws" / "config"))
    if not path.is_file():
        return []
    cfg = configparser.RawConfigParser()
    try:
        cfg.read(path)
    except configparser.Error:
        return []
    out = []
    for section in cfg.sections():
        name = section[len("profile "):] if section.startswith("profile ") else section
        if section != "default" and not section.startswith("profile "):
            continue  # sso-session and services blocks are not profiles
        out.append({"name": name, "region": cfg.get(section, "region", fallback=""),
                    "sso": cfg.has_option(section, "sso_session") or cfg.has_option(section, "sso_start_url")})
    return out


def gcloud_settings():
    """The active gcloud configuration's project and region, read from its file."""
    import configparser
    base = Path(os.environ.get("CLOUDSDK_CONFIG", Path.home() / ".config" / "gcloud"))
    active = (base / "active_config").read_text().strip() if (base / "active_config").is_file() else "default"
    path = base / "configurations" / f"config_{active}"
    if not path.is_file():
        return {}
    cfg = configparser.RawConfigParser()
    try:
        cfg.read(path)
    except configparser.Error:
        return {}
    return {k: v for k, v in {"project": cfg.get("core", "project", fallback=""),
                              "region": cfg.get("compute", "region", fallback=""),
                              "zone": cfg.get("compute", "zone", fallback="")}.items() if v}


def existing_chat():
    """Chat settings from agents already in this repo, so a new agent joins the same place.
    Skips placeholders such as FILL_IN_*. Returns {} when there is nothing to copy."""
    def real(v):
        return [str(x) for x in (v or []) if str(x).strip() and not str(x).startswith("FILL_IN")]
    found = []
    for path in sorted((ROOT / "agents").glob("*/agent.yaml"), key=lambda q: q.stat().st_mtime, reverse=True):
        try:
            plats = ((render.read_yaml(path).get("access") or {}).get("platforms") or {})
        except Exception:
            continue
        for plat, cfg in plats.items():
            if not isinstance(cfg, dict) or cfg.get("enabled") is False or plat not in ("slack", "telegram"):
                continue
            home = str(cfg.get("homeChannel") or "")
            found.append({"from": path.parent.name, "platform": plat,
                          "homeChannel": "" if home.startswith("FILL_IN") else home,
                          "allowedUsers": real(cfg.get("allowedUsers")), "adminUsers": real(cfg.get("adminUsers")),
                          "freeResponseChannels": real(cfg.get("freeResponseChannels"))})
    return next((c for c in found if c["homeChannel"] or c["adminUsers"]), found[0] if found else {})


def scan_integrations():
    """Which integrations this repo and its neighbours use, with the evidence for each.
    Reads manifests and example env files only: never .env, never file contents beyond
    dependency names and variable names. Scans this repo and the folders next to it
    (or AGENT_WORKSPACE), at most 40 repos."""
    import glob, fnmatch
    manifests = {p.stem: render.read_yaml(p) for p in sorted((ROOT / "presets" / "integrations").glob("*.yaml"))}
    base = Path(os.environ.get("AGENT_WORKSPACE") or ROOT.parent)
    repos = [ROOT] + sorted(d for d in base.iterdir() if d.is_dir() and d != ROOT and (d / ".git").exists())[:39] if base.is_dir() else [ROOT]
    found = {}

    def hit(iid, why):
        found.setdefault(iid, [])
        if why not in found[iid] and len(found[iid]) < 3:
            found[iid].append(why)

    for repo in repos:
        packages, envkeys = {}, {}
        for pj in [repo / "package.json", *repo.glob("apps/*/package.json"), *repo.glob("packages/*/package.json")]:
            try:
                d = json.loads(pj.read_text())
            except (OSError, ValueError):
                continue
            for k in {**(d.get("dependencies") or {}), **(d.get("devDependencies") or {})}:
                packages.setdefault(k, repo.name)
        for req in [*repo.glob("requirements*.txt"), repo / "pyproject.toml"]:
            try:
                for line in req.read_text().splitlines():
                    m = re.match(r"\s*\"?([A-Za-z0-9_.\-]+)", line)
                    if m:
                        packages.setdefault(m.group(1).lower(), repo.name)
            except OSError:
                continue
        for ex in (".env.example", ".env.sample", ".env.template", ".dev.vars.example"):
            try:
                for line in (repo / ex).read_text().splitlines():
                    m = re.match(r"\s*(?:export\s+)?([A-Z][A-Z0-9_]+)\s*=", line)
                    if m:
                        envkeys.setdefault(m.group(1), repo.name)
            except OSError:
                continue
        for iid, m in manifests.items():
            det = m.get("detect") or {}
            for pat in det.get("packages") or []:
                for pkg, where in packages.items():
                    if fnmatch.fnmatch(pkg, pat.lower() if not pat.startswith("@") else pat):
                        hit(iid, f"{pkg} in {where}")
            for key in det.get("env") or []:
                if key in envkeys:
                    hit(iid, f"{key} in {envkeys[key]}")
            for f in det.get("files") or []:
                if (repo / f).exists():
                    hit(iid, f"{f} in {repo.name}")
    remote = git_remote_info()
    if remote.get("githubOrg"):
        hit("github", f"repo on github.com/{remote['githubOrg']}")
    if shutil.which("gh") and (Path.home() / ".config" / "gh" / "hosts.yml").exists():
        hit("github", "GitHub CLI signed in")
    return found


def cmd_detect():
    """What this machine already knows, so the form can fill it in. Prints JSON."""
    profiles = aws_profiles()
    preferred = os.environ.get("AWS_PROFILE") or (profiles[0]["name"] if len(profiles) == 1 else "")
    print(json.dumps({"git": git_remote_info(), "aws": {"profiles": profiles, "preferred": preferred},
                      "gcp": gcloud_settings(), "chat": existing_chat(), "integrations": scan_integrations(), "project": slug(ROOT.name.replace("-agents", "")) or ""}))


def gh_json(*args):
    out = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=20)
    if out.returncode:
        raise RuntimeError(out.stderr.strip() or "gh failed")
    return json.loads(out.stdout or "null")


def cmd_github():
    """The signed-in GitHub CLI account and its organisations, for the form's repo picker."""
    try:
        login = gh_json("api", "user", "--jq", "{login: .login}")["login"]
        orgs = [o["login"] for o in gh_json("api", "user/orgs", "--paginate")]
    except FileNotFoundError:
        return print(json.dumps({"error": "The GitHub CLI is not installed."}))
    except (RuntimeError, subprocess.SubprocessError, json.JSONDecodeError, KeyError, TypeError):
        return print(json.dumps({"error": "The GitHub CLI is not signed in. Run gh auth login."}))
    print(json.dumps({"login": login, "orgs": orgs}))


def cmd_repos(owner):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", owner or ""):
        sys.exit("repos: give a GitHub user or organisation name")
    try:
        repos = gh_json("repo", "list", owner, "--limit", "300", "--no-archived",
                        "--json", "name,isPrivate,pushedAt")
    except (OSError, RuntimeError, subprocess.SubprocessError, json.JSONDecodeError):
        return print(json.dumps({"error": f"Could not list the repos of {owner}."}))
    repos.sort(key=lambda x: x.get("pushedAt") or "", reverse=True)
    print(json.dumps({"owner": owner, "repos": [{"name": x["name"], "private": x["isPrivate"]} for x in repos]}))


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ("catalog", "detect", "github", "repos", "apply", "secrets"):
        sys.exit(__doc__)
    if sys.argv[1] == "catalog":
        cmd_catalog()
    elif sys.argv[1] == "detect":
        cmd_detect()
    elif sys.argv[1] == "github":
        cmd_github()
    elif sys.argv[1] == "repos":
        cmd_repos(sys.argv[2] if len(sys.argv) > 2 else "")
    elif sys.argv[1] == "apply":
        cmd_apply(sys.argv[2])
    else:
        cmd_secrets()
