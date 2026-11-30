---
status: accepted
---

# The tool runs without an LLM service

This tool is a standalone service. Nothing it does at runtime calls a language
model, and nothing it ships depends on one being reachable, funded or
available. An LLM is a development aid in this repository, never a component of
the product.

## Why this is fixed now rather than later

The constraint is cheap to hold and expensive to recover. At the time of
writing, `pyproject.toml` declares no model-provider dependency and no module
under `src/` imports one, so recording the decision costs nothing today. The
alternative — discovering the constraint after a convenience call to a model
has been added somewhere in a measurement path — means every number the tool
has ever produced becomes unreproducible, because the model behind that call
is versioned by its vendor and not by us.

That matters more here than in most projects. This tool produces measurements
that are compared against Rijkswaterstaat and EuRIS published figures, and a
measurement is only a measurement if a second party can re-run it and obtain
the same value. A model call in the pipeline makes a result that depends on a
vendor's deployment, which is not a property any KPI may have.

It also keeps the deliverable contributable. The work is destined for
`TUDelft-CITG/ais-colab`, where an institutional maintainer must be able to run
it without holding an API key.

## What this forbids

- A model-provider dependency in `pyproject.toml` or any extra.
- A network call to a model provider from any code path, including optional
  ones behind a flag or an environment variable.
- Documentation that instructs a user to obtain an API key in order to use the
  tool.
- A measurement, classification or verdict whose value depends on model output
  — including one produced once by a model and then committed as a constant,
  unless it is recorded as a human-reviewed decision with its derivation
  stated.

## What this permits

Agents may read, write and refactor this repository, and may generate its
documentation and tests. The output is ordinary code that runs on its own.

Where a task genuinely needs judgement at scale — classifying free-text vessel
names, say — the decision is to do without rather than to embed a model. If
such a task ever becomes necessary, it arrives as a new ADR superseding this
one, with the reproducibility question answered in it.

## Consequences

The `/implement` and `/implement-spec` flows gain a standing constraint that
holds for every ticket: a feature that would need a model at runtime is not
implementable as specified, and the ticket goes back for redesign rather than
being satisfied with a model call.

The dependency list follows it too. Tooling that exists to support coding
agents is not a dependency of the tool, so it is not declared in
`pyproject.toml` or `.devcontainer/Dockerfile` however convenient that would
be. `gh` is the worked example: the issue tracker runs on it and no code path
touches it, so it belongs in the developer's local devcontainer, outside this
repository. The test is who needs it, not who installed it — `p7zip-full` is
needed by `src/ais_shader/preprocessing.py` and so is declared.

This keeps the declared environment an honest statement of what the software
requires. A maintainer at `TUDelft-CITG` who builds from `.devcontainer/` gets
what the tool needs and nothing that only an agent needed.

Provenance follows the same principle. Contributions to `upstream` carry no LLM
information, as set out in
[`docs/agents/contributing-upstream.md`](../agents/contributing-upstream.md).
