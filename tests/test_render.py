"""Rules the renderer enforces, grouped by rule. Run: tools/py -m unittest discover tests"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "runtime"))
import render  # noqa: E402

PROJECT = """
project: acme
timezone: Asia/Singapore
owner: {name: Sam, mention: "<@U0OWNER>"}
github: {org: acme-inc}
model: {provider: openai-codex, default: gpt-6.1-sol, contextLength: 272000}
deploy: {mode: aws-docker, secrets: {backend: aws-ssm, prefix: /acme-agents}}
"""

DEV = """
role: developer
displayName: Acme Dev
access:
  platforms:
    slack:
      enabled: true
      allowedUsers: [U0AAA, U0BBB]
      homeChannel: C0HOME
secrets: [SLACK_BOT_TOKEN, SLACK_APP_TOKEN]
env: {SENTRY_ORG: acme}
tasks:
  - preset: triage
  - preset: daily-audit
"""


class RepoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for d in ("presets", "soul", "skills", "scripts", "plugins"):
            shutil.copytree(ROOT / d, self.tmp / d)
        (self.tmp / "project.yaml").write_text(PROJECT)
        self.agent("dev", DEV)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def agent(self, name, text):
        (self.tmp / "agents" / name).mkdir(parents=True, exist_ok=True)
        (self.tmp / "agents" / name / "agent.yaml").write_text(text)

    def render(self, name="dev"):
        files, assets = render.render_agent(render.Repo(self.tmp), name)
        return files, assets

    def refuses(self, text, fragment):
        self.agent("dev", text)
        with self.assertRaises(render.RenderError) as ctx:
            self.render()
        self.assertIn(fragment, str(ctx.exception))


class ChatAccess(RepoCase):
    def test_slack_without_a_list_answers_workspace_members_only(self):
        self.agent("dev", DEV.replace("allowedUsers: [U0AAA, U0BBB]", "allowedUsers: []"))
        files, assets = self.render()
        self.assertIn("SLACK_ALLOW_ALL_USERS=true\n", files["env"])
        self.assertNotIn("SLACK_ALLOWED_USERS", files["env"])
        self.assertIn("slack-members-only", render.load_yaml(files["config.yaml"])["plugins"]["enabled"])
        # Platform plugins time out at Hermes' 10 s default on a small VM; the gateway then starts without them.
        self.assertEqual(render.load_yaml(files["config.yaml"])["plugins"]["load_timeout_seconds"], 60)
        self.assertIn("slack-members-only", assets["plugins"])

    def test_peer_agents_can_hand_work_over_and_no_other_bot_can(self):
        peers = "      peers: [{id: U0SREBOT, name: SRE}]\n"
        self.agent("dev", DEV.replace("      homeChannel: C0HOME\n", "      homeChannel: C0HOME\n" + peers))
        files, _ = self.render()
        cfg = render.load_yaml(files["config.yaml"])
        self.assertEqual(cfg["platforms"]["slack"]["extra"]["allow_bots"], "mentions")
        self.assertTrue(cfg["gateway"]["bot_loop_guard"]["bot_replies_expect_reply"])
        self.assertIn("SLACK_ALLOWED_USERS=U0AAA,U0BBB,U0SREBOT\n", files["env"])
        self.assertIn("- **Agents you can hand work to:** SRE (<@U0SREBOT>)", files["SOUL.md"])
        soul = files["SOUL.md"]
        self.assertIn("### Handoffs", soul.split("## How you work")[1].split("## Guardrails")[0])
        self.assertIn("Never mention it in an acknowledgement", soul.split("## Guardrails")[1])
        # Members-only mode: the plugin lets only the named peer bots through.
        self.agent("dev", DEV.replace("allowedUsers: [U0AAA, U0BBB]", "allowedUsers: []").replace("      homeChannel: C0HOME\n", "      homeChannel: C0HOME\n" + peers))
        files, _ = self.render()
        self.assertIn("SLACK_PEER_BOTS=U0SREBOT\n", files["env"])
        # No peers: bots stay out, and no bot setting is written.
        self.agent("dev", DEV)
        cfg = render.load_yaml(self.render()[0]["config.yaml"])
        self.assertNotIn("allow_bots", cfg["platforms"]["slack"]["extra"])

    def test_no_admins_means_nobody_runs_admin_commands(self):
        self.agent("dev", DEV.replace("allowedUsers: [U0AAA, U0BBB]", "allowedUsers: []"))
        files, _ = self.render()
        self.assertEqual(render.load_yaml(files["config.yaml"])["slack"]["allow_admin_from"], [render.NO_ADMIN])

    def test_telegram_without_a_list_answers_its_own_group_only(self):
        tg = DEV.replace("slack:", "telegram:").replace("allowedUsers: [U0AAA, U0BBB]", "allowedUsers: []") \
            .replace("homeChannel: C0HOME", "homeChannel: '-1001'").replace("[SLACK_BOT_TOKEN, SLACK_APP_TOKEN]", "[TELEGRAM_BOT_TOKEN]")
        self.agent("dev", tg)
        files, _ = self.render()
        self.assertIn("TELEGRAM_GROUP_ALLOWED_CHATS=-1001\n", files["env"])
        self.assertNotIn("TELEGRAM_ALLOWED_USERS", files["env"])
        # Admin slash commands are gated per scope, as on Slack: with no admin, nobody runs them.
        tg_cfg = render.load_yaml(files["config.yaml"])["telegram"]
        self.assertEqual(tg_cfg["allow_admin_from"], [render.NO_ADMIN])
        self.assertEqual(tg_cfg["group_allow_admin_from"], [render.NO_ADMIN])
        self.agent("dev", tg.replace("allowedUsers: []", "allowedUsers: []\n      adminUsers: ['12345']"))
        self.assertEqual(render.load_yaml(self.render()[0]["config.yaml"])["telegram"]["group_allow_admin_from"], ["12345"])

    def test_telegram_without_a_list_or_a_group_is_refused(self):
        tg = DEV.replace("slack:", "telegram:").replace("allowedUsers: [U0AAA, U0BBB]", "allowedUsers: []") \
            .replace("      homeChannel: C0HOME\n", "").replace("[SLACK_BOT_TOKEN, SLACK_APP_TOKEN]", "[TELEGRAM_BOT_TOKEN]") \
            .replace("  - preset: triage\n  - preset: daily-audit\n", "  []\n").replace("tasks:\n  []", "tasks: []")
        self.refuses(tg, "anyone could message")

    def test_slack_needs_both_tokens(self):
        self.refuses(DEV.replace("secrets: [SLACK_BOT_TOKEN, SLACK_APP_TOKEN]", "secrets: [SLACK_BOT_TOKEN]"), "SLACK_APP_TOKEN")

    def test_allow_list_and_admins_reach_env_and_config(self):
        files, _ = self.render()
        self.assertIn("SLACK_ALLOWED_USERS=U0AAA,U0BBB\n", files["env"])
        cfg = render.load_yaml(files["config.yaml"])
        self.assertEqual(cfg["slack"]["allow_admin_from"], ["U0AAA"])
        self.assertTrue(cfg["slack"]["strict_mention"])

    def test_env_cannot_widen_the_allow_list(self):
        for line in ('SLACK_ALLOWED_USERS: "*"', 'GATEWAY_ALLOW_ALL_USERS: "true"', 'SLACK_HOME_CHANNEL: C0OTHER'):
            with self.subTest(line=line):
                self.refuses(DEV.replace("env: {SENTRY_ORG: acme}", "env: {SENTRY_ORG: acme, %s}" % line), "opens access")

    def test_agent_with_no_surface_and_no_tasks_is_refused(self):
        self.refuses("scope: {mission: x}\nmodel: {}\n", "nothing can ever reach it")


class PostureMatchesWrites(RepoCase):
    def test_scoped_write_without_writes_is_refused(self):
        self.refuses(DEV.replace("role: developer", "scope: {mission: x, posture: scoped-write}"), "scope.writes lists nothing")

    def test_read_only_with_writes_is_refused(self):
        self.refuses(DEV.replace("role: developer", "role: developer\nscope: {posture: read-only}"), "posture is read-only")

    def test_writes_appear_in_soul(self):
        files, _ = self.render()
        self.assertIn("## What you may change", files["SOUL.md"])
        self.assertIn("open pull requests ready for review", files["SOUL.md"])
        self.assertIn("branches named feature/<short-summary>", files["SOUL.md"])
        self.assertIn("your organisation's GitHub repositories", files["SOUL.md"])
        self.assertNotIn("GITHUB_ORG", files["SOUL.md"])
        self.assertIn("DEV_WORKSPACE_PR=ready\n", files["env"])
        self.assertNotIn("draft", files["SOUL.md"].lower())
        # Commits carry the agent's own name, not a bare "agent".
        self.assertIn("AGENT_GIT_NAME=Acme Dev\n", files["env"])
        self.assertIn("AGENT_GIT_EMAIL=dev@acme-agents.invalid\n", files["env"])

    def test_sre_opens_ready_pull_requests_without_being_asked(self):
        self.agent("dev", DEV.replace("role: developer", "role: sre"))
        files, _ = self.render()
        self.assertIn("DEV_WORKSPACE_PR=ready\n", files["env"])
        self.assertNotIn("draft pull requests", files["SOUL.md"])
        self.assertNotIn("only when a person asks", files["SOUL.md"])


    def test_role_files_read_as_written_without_steps_the_agent_cannot_do(self):
        soul = self.render()[0]["SOUL.md"]
        how = soul.split("## How you work")[1].split("## Tools and skills available")[0]
        for part in ("### Request handling", "### Development workflow", "**Step 1. Branch**", "`feature/<ticket code>-<summary>`",
                     "**Step 7. Self-review**", "**Step 10. Follow review through to handover**", "### Error investigations", "### Scheduled tasks"):
            self.assertIn(part, how)
        self.assertNotIn("- ###", how)
        guardrails = soul.split("## Guardrails")[1].split("## Communication style")[0]
        for part in ("### Engineering safety", "### Data protection", "### Untrusted content", "### Agent interactions"):
            self.assertIn(part, guardrails)
        self.assertIn("Be autonomous in execution, conservative in authority", soul.split("## Communication style")[1])
        for cannot in ("Spec Kit", "subagent", "screenshot", "hotfix/", "proofreading tool", "resolve threads", "draft"):
            self.assertNotIn(cannot, soul)

        self.agent("dev", DEV.replace("role: developer", "role: product-assistant"))
        soul = self.render()[0]["SOUL.md"]
        how = soul.split("## How you work")[1].split("## Tools and skills available")[0]
        for part in ("### Request management", "**Step 4. Confirm**", "Do not create a ticket until the requester confirms the brief.",
                     "### Technical escalation", "### Memory and context", "### Scheduled tasks"):
            self.assertIn(part, how)
        self.assertNotIn("- ###", how)
        self.assertIn("### Operational safety", soul.split("## Guardrails")[1])
        self.assertIn("conservative in making commitments", soul.split("## Communication style")[1])
        self.assertNotIn("Obtain authorisation before making material changes to an existing ticket", soul)

        self.agent("dev", DEV.replace("role: developer", "role: sre"))
        soul = self.render()[0]["SOUL.md"]
        how = soul.split("## How you work")[1].split("## Tools and skills available")[0]
        for part in ("### Task execution", "### Issue tracking and deduplication", "### Investigation workflow",
                     "### Corrective development workflow", "`feature/<ticket code>-<summary>`", "### Incident reporting", "### Scheduled reporting"):
            self.assertIn(part, how)
        self.assertNotIn("- ###", how)
        self.assertIn("### Production safety", soul.split("## Guardrails")[1])
        self.assertIn("conservative in remediation", soul.split("## Communication style")[1])
        for cannot in ("subagent", "screenshot", "recordings", "draft pull request"):
            self.assertNotIn(cannot, soul)


class RoleMerging(RepoCase):
    def test_agent_limits_add_to_role_limits(self):
        self.agent("dev", DEV.replace("role: developer", "role: sre") + "scope:\n  hardLimits: [Never touch billing.]\n")
        files, _ = self.render()
        self.assertIn("Never touch billing.", files["SOUL.md"])
        self.assertIn("Never directly access production databases or customer data.", files["SOUL.md"])
        self.assertLess(files["SOUL.md"].index("Never directly access production"), files["SOUL.md"].index("Never touch billing."))

    def test_agent_playbooks_replace_role_playbooks(self):
        self.agent("dev", DEV + "scope:\n  playbooks: [Answer in haiku.]\n")
        soul = self.render()[0]["SOUL.md"]
        self.assertIn("Answer in haiku.", soul)
        self.assertIn("## How you work\n\n- Answer in haiku.\n", soul)
        self.assertNotIn("### Request handling", soul)

    def test_agent_style_replaces_the_shared_style_only(self):
        self.agent("dev", DEV + "scope:\n  style: Answer in two sentences at most.\n")
        soul = self.render()[0]["SOUL.md"]
        self.assertIn("Answer in two sentences at most.", soul)
        self.assertNotIn("Lead with the outcome", soul)
        self.assertIn("so two agents cannot loop", soul)

    def test_agent_secrets_add_to_role_secrets(self):
        files, _ = self.render()
        keys = [line.split("\t")[0] for line in files["secrets.tsv"].splitlines()]
        self.assertEqual(keys, ["GH_PAT", "SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"])


class TasksRenderToHermesJobs(RepoCase):
    def test_schedules_run_in_the_projects_timezone(self):
        files, _ = self.render()
        # Hermes reads cron in config.yaml's timezone; without it, the container's local time.
        self.assertEqual(render.load_yaml(files["config.yaml"])["timezone"], "Asia/Singapore")
        triage = next(j for j in json.loads(files["jobs.json"])["jobs"] if j["name"] == "triage")
        self.assertEqual(triage["schedule"]["expr"], "30 9-17/2 * * 1-5")

    def test_jobs_use_home_delivery_and_failure_channel(self):
        files, _ = self.render()
        jobs = json.loads(files["jobs.json"])["jobs"]
        triage = next(j for j in jobs if j["name"] == "triage")
        self.assertEqual(triage["deliver"], "slack:C0HOME")
        self.assertEqual(triage["failure_deliver"], "slack:C0HOME")
        self.assertEqual(triage["skills"], ["issue-ledger", "repo-checkout", "dev-workspace"])
        self.assertEqual(triage["schedule"], {"kind": "cron", "expr": "30 9-17/2 * * 1-5", "display": "30 9-17/2 * * 1-5"})

    def test_triage_watches_what_the_team_names(self):
        jobs = json.loads(self.render()[0]["jobs.json"])["jobs"]
        self.assertIn("New or regressed errors in Sentry", next(j for j in jobs if j["name"] == "triage")["prompt"])
        self.agent("dev", DEV.replace("  - preset: triage\n", "  - {preset: triage, guidance: 'Unanswered questions in #support.'}\n"))
        prompt = next(j for j in json.loads(self.render()[0]["jobs.json"])["jobs"] if j["name"] == "triage")["prompt"]
        self.assertIn("Unanswered questions in #support.", prompt)
        self.assertNotIn("{{guidance}}", prompt)
        self.agent("dev", DEV + "integrations: [sentry]\n")
        triage = next(j for j in json.loads(self.render()[0]["jobs.json"])["jobs"] if j["name"] == "triage")
        self.assertIn("sentry-query", triage["skills"])  # the guidance names Sentry; the run must reach sentry-api
        self.refuses(DEV.replace("  - preset: triage\n", "  - {preset: triage, guidance: ''}\n"), "needs guidance")

    def test_daily_audit_runs_the_health_checks_first(self):
        files, assets = self.render()
        job = next(j for j in json.loads(files["jobs.json"])["jobs"] if j["name"] == "daily-audit")
        self.assertEqual(job["script"], "daily_audit.sh")
        self.assertNotIn("no_agent", job)
        for helper in ("daily_audit.sh", "context_file_check.py", "cron_health_check.py", "ledger_maintenance.sh"):
            self.assertIn(helper, assets["scripts"])

    def test_task_skill_must_be_granted(self):
        self.refuses(DEV.replace("role: developer", "role: product-assistant")
                     + "  - {name: odd, schedule: '0 9 * * *', prompt: hi, skills: [dev-workspace]}\n", "add it to access.skills")

    def test_bad_cron_is_refused(self):
        self.refuses(DEV + "  - {name: odd, schedule: 'every day', prompt: hi}\n", "5-field cron")

    def test_duplicate_task_is_refused(self):
        self.refuses(DEV + "  - preset: daily-audit\n", "declared twice")


class SecretIdsFollowTheBackend(RepoCase):
    def test_aws_ssm_paths(self):
        files, _ = self.render()
        self.assertIn("GH_PAT\t/acme-agents/dev/GH_PAT\trequired", files["secrets.tsv"])

    def test_gcp_names(self):
        (self.tmp / "project.yaml").write_text(PROJECT.replace("backend: aws-ssm, prefix: /acme-agents", "backend: gcp-secret-manager, prefix: agents-"))
        files, _ = self.render()
        self.assertIn("GH_PAT\tagents-dev-gh-pat\trequired", files["secrets.tsv"])

    def test_names_hermes_scrubs_are_refused(self):
        self.refuses(DEV + "optionalSecrets: [GITHUB_TOKEN]\n", "scrubbed by Hermes")


class IntegrationsAddTheirTokenAndDocs(RepoCase):
    def test_integration_adds_secret_settings_and_soul_entry(self):
        self.agent("dev", DEV.replace("env: {SENTRY_ORG: acme}",
                   "env: {SENTRY_ORG: acme, JIRA_BASE_URL: 'https://acme.atlassian.net', JIRA_EMAIL: a@acme.com}")
                   + "integrations: [linear, jira]\n")
        files, _ = self.render()
        keys = [line.split("\t")[0] for line in files["secrets.tsv"].splitlines()]
        self.assertIn("LINEAR_API_KEY", keys)
        self.assertIn("JIRA_API_TOKEN", keys)
        soul = files["SOUL.md"]
        self.assertIn("- **Linear** (read only): `service-api linear <METHOD> <path>`", soul)
        # Tokens never reach the agent's commands: the wrapper reads them from the agent's .env.
        for leak in ("$LINEAR_API_KEY", "$JIRA_API_TOKEN", "Authorization:", "with `curl`"):
            self.assertNotIn(leak, soul)
        services = json.loads(files["services.json"])
        self.assertEqual(services["jira"]["base"], "https://acme.atlassian.net/rest/api/3")
        self.assertEqual(services["jira"]["auth"], {"basic": ["a@acme.com", "JIRA_API_TOKEN"]})
        self.assertEqual(services["linear"]["auth"], {"raw": "LINEAR_API_KEY"})
        self.assertFalse(services["linear"]["write"])

    def test_the_service_api_wrapper_holds_each_service_to_its_access(self):
        self.agent("dev", DEV + "integrations: [stripe, linear]\n")
        files, assets = self.render()
        self.assertIn("service-api", assets["skills"])
        out = render.write_agent(render.Repo(self.tmp), "dev", self.tmp / "out")
        skill = out / "files" / "skills" / "shared" / "service-api"
        (self.tmp / "env").write_text("STRIPE_API_KEY=sk_test_x\nLINEAR_API_KEY=lin_x\n")
        def call(*args, stdin=""):
            env = {"PATH": "/usr/bin:/bin", "HERMES_ENV_FILE": str(self.tmp / "env"), "SERVICE_API_CONFIG": str(skill / "services.json")}
            return subprocess.run([str(skill / "service-api"), *args], input=stdin, env=env, capture_output=True, text=True)
        refused = call("stripe", "POST", "/refunds")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("read only", refused.stderr)
        mutation = call("linear", "POST", "", "--data", '{"query": "mutation { issueCreate { success } }"}')
        self.assertIn("read only", mutation.stderr)
        self.assertIn("not set up", call("notion", "GET", "/users").stderr)
        for r in (refused, mutation):
            self.assertNotIn("sk_test_x", r.stdout + r.stderr)

    def test_tools_are_read_only_unless_set_to_read_and_write(self):
        self.agent("dev", DEV.replace("env: {SENTRY_ORG: acme}",
                   "env: {SENTRY_ORG: acme, JIRA_BASE_URL: 'https://acme.atlassian.net', JIRA_EMAIL: a@acme.com}")
                   + "integrations: [linear, jira]\nwriteIntegrations: [linear]\n")
        soul = self.render()[0]["SOUL.md"]
        self.assertIn("- **Linear** (read and write):", soul)
        self.assertIn("- **Jira** (read only):", soul)
        self.assertIn("- Create and update data in Linear through its API.", soul.split("## What you may change")[1])
        self.refuses(DEV + "integrations: [linear]\nwriteIntegrations: [jira]\n", "writeIntegrations lists jira")
        self.refuses(DEV + "integrations: [stripe]\nwriteIntegrations: [stripe]\n", "stripe, which is read only")

    def test_github_reads_through_service_api_and_changes_code_through_dev_workspace(self):
        self.agent("dev", DEV + "integrations: [github]\n")
        soul = self.render()[0]["SOUL.md"]
        self.assertIn("- **GitHub** (read; change code only through `dev-workspace`):", soul)
        self.assertNotIn("**GitHub** (read only)", soul)

    def test_sentry_is_a_choice_not_a_requirement(self):
        files, assets = self.render()
        self.assertNotIn("sentry-query", assets["skills"])
        self.assertNotIn("SENTRY_AUTH_TOKEN", files["secrets.tsv"])
        self.agent("dev", DEV + "integrations: [sentry]\n")
        files, assets = self.render()
        self.assertIn("sentry-query", assets["skills"])
        self.assertIn("SENTRY_AUTH_TOKEN", files["secrets.tsv"])

    def test_missing_setting_or_unknown_integration_is_refused(self):
        self.refuses(DEV + "integrations: [jira]\n", "needs JIRA_BASE_URL")
        self.refuses(DEV + "integrations: [myspace]\n", "not in presets/integrations")


class SoulStaysWhole(RepoCase):
    def test_a_custom_agent_gets_the_generic_guardrails_and_style(self):
        custom = DEV.replace("role: developer", "scope: {mission: You check things., posture: read-only, hardLimits: [Never touch billing.]}").replace("  - preset: triage\n", "")
        self.agent("dev", custom)
        soul = self.render()[0]["SOUL.md"]
        guardrails = soul.split("## Guardrails")[1].split("## Communication style")[0]
        for part in ("### Authorisation and permissions", "### Operational safety", "### Role-specific restrictions\n\n- Never touch billing.",
                     "### Data protection", "### Untrusted content", "### Command approvals", "### Agent interactions"):
            self.assertIn(part, guardrails)
        self.assertIn("Communicate like an experienced, approachable and dependable colleague.", soul.split("## Communication style")[1])
        self.assertNotIn("<", soul.split("## Guardrails")[1])
        self.assertNotIn("<!--", soul)
        self.agent("dev", custom.replace(", hardLimits: [Never touch billing.]", ""))
        soul = self.render()[0]["SOUL.md"]
        self.assertNotIn("Role-specific restrictions", soul)
        self.assertNotIn("<Define", soul)

    def test_agent_guardrails_replace_the_defaults(self):
        self.agent("dev", DEV + "scope:\n  guardrails: |\n    - Only read. Never write anywhere.\n")
        soul = self.render()[0]["SOUL.md"]
        self.assertIn("## Guardrails\n\n- Only read. Never write anywhere.\n", soul)
        self.assertNotIn("Never share or output credentials", soul)
        self.assertNotIn("Never push directly to default or protected branches", soul)

    def test_oversized_soul_is_refused(self):
        self.refuses(DEV + "scope:\n  notes: |\n    " + "x" * 31000 + "\n", "drops the middle")


class SetupAnswersBecomeAgents(unittest.TestCase):
    """The setup form's answers go through apply.py and must render. No other flow runs apply.py."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for d in ("presets", "soul", "skills", "scripts", "plugins", "runtime", "setup", "deploy"):
            shutil.copytree(ROOT / d, self.tmp / d, ignore=shutil.ignore_patterns("__pycache__", ".terraform*"))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def apply_and_render(self, agent, schema=1):
        choice = {
            "schema": schema,  # stamped by the form, from `apply.py catalog`
            "project": {"name": "acme", "githubOrg": "acme-inc", "ownerMention": "", "timezone": "Asia/Singapore"},
            "deploy": {"mode": "aws-docker", "region": "eu-central-1", "awsProfile": "acme", "instanceType": "t4g.small",
                       "spot": True, "budgetUsd": 20, "budgetEmail": "", "repoUrl": "ssh://git@ssh.github.com:443/acme-inc/acme-agents.git"},
            "model": {"provider": "openai-codex", "default": "gpt-6.1-sol", "contextLength": 272000},
            "agents": [{"name": "ada", "displayName": "Ada", "chats": {"slack": {"homeChannel": "C0HOME"}},
                        "integrations": [], "env": {}, "tasks": [], "customJobs": [], **agent}],
        }
        (self.tmp / "choice.json").write_text(json.dumps(choice))
        run = subprocess.run([sys.executable, "setup/apply.py", "apply", "choice.json"], cwd=self.tmp, capture_output=True, text=True)
        if schema != 1:
            return run
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        return render.render_agent(render.Repo(self.tmp), "ada")

    def test_a_custom_agent_with_triage_gets_the_ledger_it_needs(self):
        files, assets = self.apply_and_render({"role": "", "mission": "You are Ada. You watch the support channel.",
                                               "tasks": [{"preset": "triage", "guidance": "Unanswered questions in #support."}]})
        self.assertIn("issue-ledger", assets["skills"])
        self.assertIn("issue-ledger", next(j for j in json.loads(files["jobs.json"])["jobs"] if j["name"] == "triage")["skills"])
        # The form's timezone becomes the schedules' timezone.
        self.assertEqual(render.load_yaml(files["config.yaml"])["timezone"], "Asia/Singapore")

    def test_answers_from_a_form_of_another_schema_are_refused_and_write_nothing(self):
        # The form ships in the agent-stack plugin, so it can be a different release.
        catalog = json.loads(subprocess.run([sys.executable, "setup/apply.py", "catalog"], cwd=self.tmp, capture_output=True, text=True).stdout)
        self.assertEqual(catalog["schema"], 1)
        run = self.apply_and_render({"role": "developer"}, schema=2)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("schema", run.stderr)
        self.assertFalse((self.tmp / "agents").exists())
        self.assertFalse((self.tmp / "project.yaml").exists())

    def test_secret_commands_target_the_chosen_account_and_keep_values_off_the_command_line(self):
        self.apply_and_render({"role": "developer", "env": {"SENTRY_ORG": "acme"}})
        out = subprocess.run([sys.executable, "setup/apply.py", "secrets"], cwd=self.tmp, capture_output=True, text=True).stdout
        cmd = next(line for line in out.splitlines() if "GH_PAT" in line)
        self.assertIn("--profile acme --region eu-central-1", cmd)
        self.assertIn("file:///dev/stdin", cmd)
        self.assertNotIn("pbpaste", out)


if __name__ == "__main__":
    unittest.main()
