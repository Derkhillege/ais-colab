# Issue tracker: GitHub

Issues live as GitHub issues on **`Derkhillege/ais-colab`**, the `origin` remote.
That repository is a fork of `TUDelft-CITG/ais-colab`, which is `upstream`.

Open issues on the fork. Upstream carries code, not our tickets — see
[`contributing-upstream.md`](./contributing-upstream.md) for what reaches it and
in what form.

## Upstream issues are input, never a destination

`TUDelft-CITG/ais-colab` has its own issue tracker, shared with the project's
other maintainers, and **our access to it is `pull` only**. No label, assignee
or state change is possible there, so the triage workflow below cannot run on
it. Verify rather than assume:

```bash
gh api repos/TUDelft-CITG/ais-colab --jq .permissions
```

Read upstream issues as **input**. When one warrants work, triage it into a
fork ticket that names it (`Upstream: TUDelft-CITG/ais-colab#24`), and do the
work against that ticket. Write nothing upstream — not a label, not a comment —
because that tracker is a conversation among maintainers and agent traffic in it
is exactly what [ADR-0004](../adr/0004-the-tool-runs-without-an-llm-service.md)
keeps out of the upstream project.

An upstream issue the maintainers opened is a raw report rather than an
agent-ready ticket, so it goes through `/triage` before `/implement` sees it.

**Specs stay local.** A spec is `.scratch/<feature-slug>/spec.md`, untracked and
on this machine only (`.gitignore` excludes `.scratch/`). GitHub carries the
tickets a spec produced; the spec itself does not leave the developer machine.
When a ticket needs spec context, quote the part it needs into the ticket body
rather than linking a path no reader can open.

## Precondition

```bash
gh auth status
```

Unauthenticated `gh`, or no `gh` on PATH, is a human step: say so and stop,
rather than falling back to writing issues as files.

`gh` is **agent tooling, not a project dependency**. It exists so that agents
can reach this tracker; the tool itself never calls it. So it is supplied by the
developer's local devcontainer, which is not in this repository, and it is
absent from `.devcontainer/Dockerfile` on purpose. Asking for it to be added
there is the wrong request — see
[`contributing-upstream.md`](./contributing-upstream.md) for the rule and
[ADR-0004](../adr/0004-the-tool-runs-without-an-llm-service.md) for why.

Set the default repo once per machine so no command below needs `--repo`:

```bash
gh repo set-default Derkhillege/ais-colab
```

## Operations

**"Publish to the issue tracker"** — opening an issue writes to a repository
other people can see, so confirm the title and body with the user before the
call, then:

```bash
gh issue create --title "<title>" --body-file <path> --label ready-for-agent
```

**"Fetch the relevant ticket"** — read the body and the full comment history,
because triage decisions land in comments:

```bash
gh issue view <N> --comments
```

**Scan the frontier** — open, unblocked, unclaimed, first by number:

```bash
gh issue list --label ready-for-agent --state open --json number,title,body
```

A ticket is unblocked when every issue its `Blocked by:` line names is closed.

**Claim** — assign yourself before any work, so two agents cannot take one
ticket:

```bash
gh issue edit <N> --add-assignee @me
```

**Comment** — conversation history appends as issue comments:

```bash
gh issue comment <N> --body "<text>"
```

**Resolve** — close with the answer as the closing comment:

```bash
gh issue close <N> --comment "<what was done, and where the code landed>"
```

## Blocking

A `Blocked by: #12, #13` line near the top of the issue body declares the
edges. Keep it in the body text, so `gh issue view` alone shows the whole graph
without a second call per issue.

GitHub's native issue dependencies express the same thing in the UI. Adding
them is a bonus; the body line stays authoritative, because that is what an
agent reads.

## Triage state

Triage roles are real GitHub labels. See
[`triage-labels.md`](./triage-labels.md) for the five strings and for the
one-time `gh label create` commands that make them exist.

```bash
gh issue edit <N> --remove-label needs-triage --add-label ready-for-agent
```
