---
name: service-api
description: Call a connected service's API (Linear, Jira, Notion, GitHub, Stripe and the rest) through the service-api wrapper, which adds the credential and enforces read-only access.
version: 1.0.0
metadata:
  hermes:
    tags: [api, integrations]
    category: shared
    requires_toolsets: [terminal]
---
# Service API

Every call to a connected service goes through this wrapper. It adds the
credential itself, so never put a token in a command, and it refuses anything
but reads for a service that is read only for you.

```bash
service-api() { /opt/data/skills/shared/service-api/service-api "$@"; }
service-api <service> <METHOD> <path> [curl options]
```

- `<service>` is the id in your instructions, for example `jira` or `linear`.
- `<path>` is added to the service's base URL. Leave it empty (`""`) for a
  GraphQL service such as Linear.
- Send a body with `--data '<json>'` or `--data @file.json`. JSON is the default
  content type.
- Do not pass `-H`, `-u` or `-K`: headers and credentials come from the setup.

Examples:

```bash
service-api jira GET "/search?jql=project=ACME%20AND%20status=Open&maxResults=20"
service-api linear POST "" --data '{"query": "{ issues(first: 10) { nodes { identifier title } } }"}'
service-api github GET "/repos/acme/web/pulls?state=open"
```

On an HTTP error the wrapper prints the response body and exits non-zero. A
`401` or `403` means the credential is wrong or lacks a scope: say so, and ask a
person to fix it. Never retry with another credential.
