---
name: security-audit
description: Cloudflare's security audit for any codebase. Use for "security audit this codebase", a pen test, a security review of a branch, diff or pull request, a threat model file, or a question about whether an app can be hacked.
---

# Security audit (Cloudflare)

This skill runs Cloudflare's open-source `security-audit` skill (MIT license) at one reviewed version.
Source: https://github.com/cloudflare/security-audit-skill

Cloudflare's files stay outside the project on purpose. When they sit inside the audited repository, the audit reads its own `THREAT-MODEL.md` as if it were the project's.

## 1. Get the reviewed version

Needs git and Node.js 18 or later. Run this in bash (Git Bash on Windows):

```bash
PIN=ff8913ca900023b4b50b7d0db54fb9c321d7d29f
SRC="$HOME/.cache/security-audit-skill/$PIN"
if [ ! -d "$SRC/.git" ]; then
  mkdir -p "$SRC" && git -C "$SRC" init -q &&
  git -C "$SRC" fetch -q --depth 1 https://github.com/cloudflare/security-audit-skill.git "$PIN" &&
  git -C "$SRC" -c advice.detachedHead=false checkout -q "$PIN"
fi
if [ "$(git -C "$SRC" rev-parse HEAD)" = "$PIN" ] && [ -z "$(git -C "$SRC" status --porcelain)" ]; then
  echo "READY: $SRC/skills/security-audit"
else
  echo "NOT READY: do not use $SRC"
fi
```

If it does not print `READY`, stop and say why. Do not use another version or another copy.

## 2. Follow Cloudflare's instructions

Read `SKILL.md` in the folder printed after `READY`, and follow it. That folder is its `SKILL_DIR`. It chooses between a quick answer, a review of one change, and a full audit.

These rules also apply:

- Before a full audit, show the plan, the number of agents, the time and the cost from `advise.cjs`, and wait for a yes. A full audit can take hours and use many millions of tokens.
- Leave out folders of copied or third-party material (libraries of documents, vendored code) with `--exclude <folder>`, and say what was left out. If the threat model file that `advise.cjs` names is inside such a folder, it is not the project's: pass `--no-threat-model` to `plan-units.cjs`. In forgewell-agents, exclude `brain`.
- Ask before the dependency check. It sends public package names and versions to osv.dev.
- Write reports outside the repository. Never commit them or publish them: they list problems that are not fixed yet.
- Audit only code the person owns or may test. Do not probe live sites.
- One run finds about half of what repeated runs find. Say so in the result, and offer a second run for important code.

## 3. Update the version

Only when the person asks. Read what changed since the commit in `PIN`, check it is safe, then change `PIN`.
