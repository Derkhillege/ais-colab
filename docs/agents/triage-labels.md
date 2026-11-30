# Triage Labels

The skills speak in terms of five canonical triage roles. This file maps those
roles to the actual labels on `Derkhillege/ais-colab` (see
[`issue-tracker.md`](./issue-tracker.md)).

The role names and the label strings are identical, so a skill naming a role
names the label:

| Role in mattpocock/skills | Label        | Meaning                                  |
| ------------------------- | ------------ | ---------------------------------------- |
| `needs-triage`            | `needs-triage`    | Maintainer needs to evaluate this issue  |
| `needs-info`              | `needs-info`      | Waiting on reporter for more information |
| `ready-for-agent`         | `ready-for-agent` | Fully specified, ready for an AFK agent  |
| `ready-for-human`         | `ready-for-human` | Requires human implementation            |
| `wontfix`                 | `wontfix`         | Will not be actioned                     |

Exactly one of these sits on an issue at a time. Moving an issue through triage
is a swap, not an add:

```bash
gh issue edit <N> --remove-label needs-triage --add-label ready-for-agent
```

## Creating them

One time per repository. `gh label create` fails on a label that already
exists, which `--force` makes idempotent:

```bash
gh label create needs-triage     --force --color FBCA04 --description "Maintainer needs to evaluate this issue"
gh label create needs-info       --force --color D4C5F9 --description "Waiting on reporter for more information"
gh label create ready-for-agent  --force --color 0E8A16 --description "Fully specified, ready for an AFK agent"
gh label create ready-for-human  --force --color 1D76DB --description "Requires human implementation"
gh label create wontfix          --force --color FFFFFF --description "Will not be actioned"
```

Confirm what exists before creating:

```bash
gh label list
```
