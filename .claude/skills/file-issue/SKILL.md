---
name: file-issue
description: Use when filing a GitHub issue for Siege Coach — carries the gh CLI syntax, priority severity mapping, epic list, and Project #1 wiring that every new issue needs.
---

# Filing a Siege Coach issue

Repo: `milanmalhotra/Siege-Coach`. Every new issue needs all four of: a type label, a priority
label, a parent epic, and a Project #1 entry with its Priority field set.

## 1. Check for duplicates first

```bash
gh issue list --repo milanmalhotra/Siege-Coach --state open --limit 100 \
  --search "<keywords>" --json number,title
```

`gh` is at `C:\Program Files\GitHub CLI\gh.exe`, authed with project scope. From Git Bash, quote
the path: `"/c/Program Files/GitHub CLI/gh.exe"`.

## 2. Create it

```bash
gh issue create --repo milanmalhotra/Siege-Coach \
  --title "<title>" --label <bug|enhancement|documentation> --label <P0|P1|P2|P3> \
  --body "<body>"
```

Priority severity mapping:

| label | means |
|---|---|
| `P0` | wrong output, or data loss |
| `P1` | breaks under realistic conditions |
| `P2` | maintenance or scaling risk |
| `P3` | minor or latent |

## 3. Attach to a parent epic

Every issue is a native sub-issue of some epic — unless the issue being filed *is* an epic. Epics
have no parent; skip this step entirely when filing one.

**Default:** attach it under the best-fitting existing theme epic. Only create a new epic for a
genuinely new theme.

| epic | theme |
|---|---|
| #106-#109 | audit remediation |
| #129 | feature roadmap |
| #130 | replay robustness |
| #131 | eval & measurement |
| #132 | LLM pipeline |
| #133 | code health & dev infrastructure |

**Caller override:** a workflow that creates its own epic supplies the parent instead, and that
wins. `bug-bash` is the current example — it creates one dated epic per run
(`Epic: Bug Bash — YYYY-MM-DD`) and attaches every finding to it, deliberately never reusing a
theme epic. When invoked from such a workflow, skip the table above entirely.

Use the GitHub MCP's `sub_issue_write` with `method: "add"`. It needs the sub-issue's **internal
id**, not its number:

```bash
gh api repos/milanmalhotra/Siege-Coach/issues/<number> --jq '.id'
```

## 4. Add to Project #1 and set Priority

```bash
gh project item-add 1 --owner milanmalhotra --url <issue-url>
```

Then set the Priority field to match the label. Both id lookups:

```bash
gh project view 1 --owner milanmalhotra --format json --jq '.id'
gh project field-list 1 --owner milanmalhotra --format json \
  --jq '.fields[] | select(.name=="Priority") | {id, options}'
gh project item-list 1 --owner milanmalhotra --limit 200 --format json \
  --jq '.items[] | select(.content.number==<number>) | .id'

gh project item-edit --id <item-id> --project-id <project-id> \
  --field-id <field-id> --single-select-option-id <option-id>
```

If the Project's auto-add workflow (a UI-only setting) is ever confirmed enabled, step 4's
`item-add` becomes unnecessary and only the Priority field needs setting.

## 5. Verify all four landed

```bash
gh issue view <number> --repo milanmalhotra/Siege-Coach \
  --json number,title,labels --jq '{number, labels: [.labels[].name]}'
gh project item-list 1 --owner milanmalhotra --limit 200 --format json \
  --jq '.items[] | select(.content.number==<number>) | {priority}'
```

Don't report the issue as filed until this shows the labels and the priority.

## Closing issues

Close an issue when its work ships, with a short comment naming the version or commit that
resolved it. Always set `state_reason`.
