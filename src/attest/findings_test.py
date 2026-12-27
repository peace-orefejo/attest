"""Public review-bot decisions and evidence boundaries, without model calls."""

from unittest.mock import patch

from attest import Attest, CheckResult, Finding, Report, Severity, check_findings

DIFF = "--- a/cart.py\n+++ b/cart.py\n@@ -1 +1 @@\n-total = 0\n+total = 1\n"


def _report(*findings):
    result = CheckResult(
        check="faithfulness",
        passed=all(f.verdict != "unsupported" for f in findings),
        findings=list(findings),
        metadata={"claims_total": len(findings)},
    )
    return Report(results=[result])


def test_only_evidenced_findings_and_answers_are_kept_in_order():
    supported = Finding(severity=Severity.PASS, verdict="supported", subject="initial total")
    contradicted = Finding(severity=Severity.FAIL, verdict="unsupported", subject="initial total")
    unknown = Finding(severity=Severity.WARN, verdict="unverifiable", subject="checkout")
    grades = [_report(supported), _report(contradicted), _report(), _report(supported, unknown)]
    with patch.object(Attest, "evaluate", side_effect=grades):
        results = check_findings(
            DIFF,
            ["Total starts at one.", "Total starts at zero.", "Interesting."],
            answers={"Impact?": "Total starts at one and checkout breaks."},
            attest=Attest(key="offline"),
        )

    assert [r.keep for r in results] == [True, False, False, False]
    assert "unsupported" in results[1].reason
    assert "No claims" in results[2].reason
    assert results[3].question == "Impact?" and "unverifiable" in results[3].reason


def test_renamed_excluded_file_stays_out_of_the_evaluators_evidence():
    renamed = (
        'diff --git "a/caf\\303\\251.py" b/public.py\n'
        'rename from "caf\\303\\251.py"\nrename to public.py\n'
        '--- "a/caf\\303\\251.py"\n+++ b/public.py\n@@ -1 +1 @@\n-old\n+private_marker\n'
    )
    visible = "diff --git a/cart.py b/cart.py\n" + DIFF
    with patch.object(Attest, "evaluate", return_value=_report()) as evaluate:
        check_findings(
            renamed + visible, ["Total changed."], attest=Attest(key="offline", exclude=["café.py"])
        )

    evaluate.assert_called_once()
    evidence = evaluate.call_args.args[0].evidence()
    assert "+total = 1" in evidence
    assert "private_marker" not in evidence
