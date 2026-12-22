"""Self-contained rewrites that make the upstream-bound branch stand alone.

The fork keeps its ADR citations. The upstream branch must not: upstream has no
docs/adr/, so each citation is replaced by the reasoning it pointed to. Each
entry is (path, old, new). `old` must occur exactly once in the file, or
apply() fails, so a rewrite that no longer matches the code is caught at build
time rather than silently skipped.

Applied by build_upstream_branch.py on every rebuild. Edit this list, not the
branch.
"""

from pathlib import Path

REWRITES = [
    ('.devcontainer/Dockerfile', 'support coding agents is not declared here — see docs/adr/0004.', 'support coding agents is not declared here: it is not a project dependency.'),
    ('docs/GLOSSARY.md', ' (see ADR-0002).', '.'),
    ('docs/euris_passage_lines.md', 'These close several questions left open in\n[ADR-0001](./adr/0001-two-layer-reference-frame-for-lock-kpis.md) and\n[ADR-0002](./adr/0002-evaluate-lock-kpis-by-verdict-ambiguity.md). Source and', 'These close several questions left open in the design of the KPI\ncomparison. Source and'),
    ('docs/euris_passage_lines.md', "- **ADR-0002's open question about configuration consistency is answered for", '- **The open question about configuration consistency is answered for'),
    ('examples/compare_lockage_inference.py', 'ADR-0003 names lockage inference the largest single risk in this work: locking', 'Lockage inference is the largest single risk in this work: locking'),
    ('examples/compare_lockage_inference.py', "These are inputs to ADR-0003's go/no-go, not the decision.", 'These are inputs to the lockage-inference go/no-go decision, not that decision.'),
    ('examples/evaluate_published_lock_kpis.py', 'ADR-0002 evaluates a KPI by whether it *determines* a verdict rather than by', 'A KPI is evaluated by whether it *determines* a verdict rather than by'),
    ('examples/evaluate_published_lock_kpis.py', "per ADR-0002's requirement to separate measurement defects", 'per the requirement to separate measurement defects'),
    ('src/ais_shader/lock_chamber_attribution.py', 'This is the join ADR-0001 insists be made explicitly.', 'This is the join that must be made explicitly.'),
    ('src/ais_shader/lock_durations.py', 'null: ADR-0003 fixes that fallback deliberately, because a decomposition built', 'null: that fallback is deliberate, because a decomposition built'),
    ('src/ais_shader/lock_durations.py', '# ADR-0003 criterion 3 wants measurement boundaries derived from observed vessel', '# The requirement is that measurement boundaries be derived from observed vessel'),
    ('src/ais_shader/lock_durations.py', 'which is the very thing criterion 3 contrasts', 'which is the very thing that requirement contrasts'),
    ('src/ais_shader/lock_durations.py', '# itself with. Flagged rather than asserted away (docs/agents/domain.md).', '# itself with. Flagged rather than asserted away.'),
    ('src/ais_shader/lock_durations.py', 'this satisfies ADR-0003 criterion 4 (waits ', 'this satisfies the requirement to detect waits under 15 minutes (waits '),
    ('src/ais_shader/lock_durations.py', 'but NOT criterion 3, which', 'but NOT the requirement that boundaries come from observed behaviour, which'),
    ('src/ais_shader/lock_durations.py', 'ADR-0002 requires proxy\n# bias be reported rather than absorbed', 'Proxy bias must be\n# reported rather than absorbed'),
    ('src/ais_shader/lock_durations.py', "# ADR-0003's bias belongs where it is acted on", '# The bias belongs where it is acted on'),
    ('src/ais_shader/lock_durations.py', 'it does not meet ADR-0003 criterion 3;', 'it does not meet the requirement that boundaries be derived from observed behaviour;'),
    ('src/ais_shader/lock_durations.py', "the proxy's contribution stays visible (ADR-0002).", "the proxy's contribution stays visible."),
    ('src/ais_shader/lock_evaluation.py', 'ADR-0001: the Richtlijnen Vaarwegen reference frame is inherited from SIVAK,', 'The Richtlijnen Vaarwegen reference frame is inherited from SIVAK,'),
    ('src/ais_shader/lock_evaluation.py', "ADR-0003's fallback needs no separate code path", 'The fallback needs no separate code path'),
    ('src/ais_shader/lock_evaluation.py', 'ADR-0002 requires proxy bias be separable from definitional divergence: a', 'Proxy bias must be separable from definitional divergence: a'),
    ('src/ais_shader/lock_offsets.py', "ADR-0002's internal-ambiguity test asks whether", 'The internal-ambiguity test asks whether'),
    ('src/ais_shader/lock_offsets.py', "which is the stronger of ADR-0002's two results.", 'which is the stronger of the two results the evaluation can yield.'),
    ('src/ais_shader/lock_passages.py', 'ADR-0001 adopts\nline-crossing geometry as the operational layer because it is the only one of', 'The operational layer is\nline-crossing geometry, because it is the only one of'),
    ('src/ais_shader/lock_passages.py', 'the separate, explicit join ADR-0001 requires be made visible,', 'the separate, explicit join that must be made visible,'),
    ('src/ais_shader/lock_passages.py', '# observe. ADR-0002 requires this recorded per method so that a divergence', '# observe. This is recorded per method so that a divergence'),
    ('src/ais_shader/lock_passages.py', "because ADR-0002's internal-ambiguity test varies exactly that value.", 'because the internal-ambiguity test varies exactly that value.'),
    ('src/ais_shader/lock_published.py', 'different numbers (ADR-0002).', 'different numbers.'),
    ('src/ais_shader/lock_published.py', 'Scope note (ADR-0001): the NIS method', 'Scope note: the NIS method'),
    ('src/ais_shader/lock_published.py', 'is unverified (ADR-0001), and the Dutch', 'is unverified, and the Dutch'),
    ('src/ais_shader/lock_published.py', "# ADR-0001: NIS's own data dictionary records", "# NIS's own data dictionary records"),
    ('src/ais_shader/lock_published.py', 'test of\n    ADR-0002 belongs to the AIS re-implementation, not here.', 'test belongs to the AIS re-implementation, not here.'),
    ('src/ais_shader/lock_published.py', 'placed, and NIS has no passage line at all (ADR-0001).', 'placed, and NIS has no passage line at all.'),
    ('src/ais_shader/lock_published.py', 'methods reaching different verdicts is not (ADR-0002).', 'methods reaching different verdicts is not.'),
    ('src/ais_shader/lock_published.py', 'duration\n        # (ADR-0001).', 'duration.'),
    ('src/ais_shader/lock_reference.py', 'ADR-0001 settles that the operational layer is built on line-crossing geometry,', 'The operational layer is built on line-crossing geometry,'),
    ('src/ais_shader/lock_reference.py', 'ADR-0001 requires the step from', 'The step from'),
    ('src/ais_shader/lock_reference.py', 'report to be visible, so', 'report must be visible, so'),
    ('src/ais_shader/lock_reference.py', "is the design choice ADR-0002's internal-ambiguity test varies.", 'is the design choice the internal-ambiguity test varies.'),
    ('src/ais_shader/lock_trend.py', "This is the third of ADR-0002's verdicts,", "This is the third of the evaluation's verdicts,"),
    ('src/ais_shader/lock_trend.py', "following ADR-0002's decision rule", "following the evaluation's decision rule"),
    ('src/ais_shader/lockages.py', 'ADR-0003 names this the largest single risk in the work:', 'This is the largest single risk in the work:'),
    ('src/ais_shader/lockages.py', "It does not answer ADR-0003's go/no-go question for Volkeraksluizen:", 'It does not answer the go/no-go question for Volkeraksluizen:'),
    ('src/ais_shader/lockages.py', "# ADR-0003's stated direction of error", '# The stated direction of error'),
    ('src/ais_shader/lockages.py', "independent.** ADR-0003\n    requires a second signal that does not share co-occupancy's failure mode,", "independent.** A second signal\n    is required that does not share co-occupancy's failure mode,"),
    ('src/ais_shader/lockages.py', 'ADR-0003 requires the check be reported:', 'The check must be reported:'),
    ('src/ais_shader/locks.py', 'Scope note (ADR-0001): the verdict', 'Scope note: the verdict'),
    ('src/ais_shader/locks.py', 'the explicit chamber attribution join that ADR-0001 requires be made visible,', 'the explicit chamber attribution join that must be made visible,'),
    ('src/ais_shader/locks.py', 'the two ambiguity flags ADR-0002 defines:', 'the two ambiguity flags the evaluation defines:'),
    ('src/ais_shader/locks.py', 'equation (ADR-0001), and', 'equation, and'),
    ('tests/test_lock_durations.py', "inferred: ADR-0003's fallback is a null, not a guess.", 'inferred: the fallback is a null, not a guess.'),
    ('tests/test_lock_durations.py', 'and ADR-0002 requires it\n    # be reported rather than absorbed', 'and it must be\n    # reported rather than absorbed'),
    ('tests/test_lock_durations.py', '# ADR-0003 criterion 3 is not met by a configured line', '# The requirement that boundaries come from observed behaviour is not met by a configured line'),
    ('tests/test_lock_evaluation.py', '# ADR-0001: the reference frame is inherited from SIVAK', '# The reference frame is inherited from SIVAK'),
    ('tests/test_lock_evaluation.py', '# ADR-0002: a divergence attributable to our proxy', '# A divergence attributable to our proxy'),
    ('tests/test_lock_offsets.py', "which is exactly ADR-0002's internal", 'which is exactly the internal'),
    ('tests/test_lock_passages.py', '# ADR-0002: the comparison must record', '# The comparison must record'),
    ('tests/test_lock_published.py', 'ADR-0002 rejects value', 'The evaluation rejects value'),
    ('tests/test_lock_published.py', '# ADR-0001: NIS is compared on published outputs only.', '# NIS is compared on published outputs only.'),
    ('tests/test_lock_reference.py', 'Tests for the lock reference layer (ticket 01, ADR-0001).', 'Tests for the lock reference layer.'),
    ('tests/test_lock_trend.py', '# ADR-0002: the crawler collects live', '# The crawler collects live'),
    ('tests/test_lockages.py', 'failure mode differs (ADR-0003).', 'failure mode differs.'),
    ('tests/test_lockages.py', '# ADR-0003: co-occupancy will UNDER-detect', '# Co-occupancy will UNDER-detect'),
    ('tests/test_lockages.py', "# ADR-0003 demands a check that does not share co-occupancy's failure mode.", "# The check must not share co-occupancy's failure mode."),
    ('tests/test_locks.py', '# ADR-0002 defines external ambiguity as', '# External ambiguity is defined as'),
    ('src/ais_shader/lock_durations.py', 'exactly the short waits criterion 4 demands.', 'exactly the short waits that the requirement to detect waits under 15 minutes calls for.'),
    ('tests/test_lock_durations.py', "assert 'NOT criterion 3' in row['arrival_caveat']", "assert 'NOT the requirement that boundaries come from observed behaviour' in row['arrival_caveat']"),
    ('tests/test_lock_durations.py', '# --- Ticket 08: waiting duration', '# --- Waiting duration'),
    ('tests/test_lock_durations.py', '# --- Ticket 09: lay-by duration and overliggers', '# --- Lay-by duration and overliggers'),
    ('tests/test_lock_evaluation.py', '# Criterion: the AIS duration table is accepted by the ticket-02 seam with', '# The AIS duration table is accepted by the verdict seam with'),
    ('tests/test_lock_reference.py', 'and from the ticket,', 'and from the requirements the tests were written against,'),
    ('.gitignore', '\n# Local issue tracker: specs and tickets stay on the developer machine\n.scratch/\n', '\n'),

]


def apply(root: Path) -> list[str]:
    """Apply every rewrite under root. Returns error messages; empty on success."""
    errors = []
    for path, old, new in REWRITES:
        target = root / path
        if not target.is_file():
            errors.append(f"{path}: file not found")
            continue
        text = target.read_text(encoding="utf-8")
        count = text.count(old)
        if count != 1:
            errors.append(f"{path}: expected 1 match, found {count}: {old[:60]!r}")
            continue
        target.write_text(text.replace(old, new), encoding="utf-8")
    return errors
