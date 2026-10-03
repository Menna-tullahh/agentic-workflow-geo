"""Real-LLM evaluation of the understanding step (P03) against the golden set. Run it by hand; it is not part of pytest.

Needs OPENAI_API_KEY (environment or .env). Uses FixedClock(FIXTURE_NOW), timezone Africa/Cairo and each item's role.

Usage:
    python scripts/eval_understanding.py
    python scripts/eval_understanding.py --only SP-01
    python scripts/eval_understanding.py --only SP-01,OS-02,C-clarify
    python scripts/eval_understanding.py --model gpt-4o --golden tests/tasks_analyzer/golden/questions.yaml

Exit code: 0 if overall >= 90 %, every family with >= 2 items >= 85 %, and Arabic >= 85 %; else 1 (2 = no API key).
Paste the summary into docs/tasks_analyzer/parts/P03_understanding.md under "Eval results".
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

import yaml  # noqa: E402

DEFAULT_GOLDEN = REPO_ROOT / "tests" / "tasks_analyzer" / "golden" / "questions.yaml"
OVERALL_MIN, FAMILY_MIN, ARABIC_MIN = 90.0, 85.0, 85.0
REQUEST_TIMEOUT_S = 60.0  # per API call; the SDK default (10 minutes) can stall a whole run


# --------------------------------------------------------------------------- comparison (pure; unit-tested)


def _fix_yaml_on(node: Any) -> Any:
    """YAML 1.1 reads an unquoted `on:` key as the boolean True; turn it back into the string "on"."""
    if isinstance(node, dict):
        return {("on" if key is True else key): _fix_yaml_on(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_fix_yaml_on(value) for value in node]
    return node


def load_golden(path: Path | str) -> list[dict]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return [_fix_yaml_on(item) for item in data["items"]]


def _values(raw: Any) -> set[str]:
    return {str(v).strip().casefold() for v in (raw or [])}


def _parse_filter(item: Any) -> tuple[str, str, set[str]]:
    if isinstance(item, dict):
        return item["field"], item["op"], _values(item.get("values"))
    return item[0], item[1], _values(item[2] if len(item) > 2 else [])


def _filter_groups(raw: list) -> list[list[tuple[str, str, set[str]]]]:
    """One group per expected filter. A filter is `[field, op, [values]]` (or a mapping with those keys); a mapping
    `{any_of: [filter, filter]}` accepts any one of the alternatives (for genuinely ambiguous mappings)."""
    return [[_parse_filter(alt) for alt in item["any_of"]] if isinstance(item, dict) and "any_of" in item
            else [_parse_filter(item)] for item in raw]


def _expected_filters(raw: list) -> list[tuple[str, str, set[str]]]:
    """Every expected filter (all alternatives of an any_of group), flattened."""
    return [alt for group in _filter_groups(raw) for alt in group]


def _compare_query(expected: dict, actual: Any, label: str) -> list[str]:
    failures: list[str] = []
    for key in ("topic", "shape", "subject", "limit", "yes_no", "stale_after_days"):
        if key in expected and getattr(actual, key) != expected[key]:
            failures.append(f"{label}.{key}: expected {expected[key]!r}, got {getattr(actual, key)!r}")
    if "group_by" in expected and list(actual.group_by) != list(expected["group_by"]):
        failures.append(f"{label}.group_by: expected {expected['group_by']}, got {actual.group_by}")
    if "metrics" in expected and not set(expected["metrics"]) <= set(actual.metrics):
        failures.append(f"{label}.metrics: expected {expected['metrics']} within {actual.metrics}")

    if "time_window" in expected:
        want, got = expected["time_window"], actual.time_window
        if got is None:
            failures.append(f"{label}.time_window: expected {want}, got none")
        else:
            for key in ("on", "preset", "n_days"):
                if key in want and getattr(got, key) != want[key]:
                    failures.append(f"{label}.time_window.{key}: expected {want[key]!r}, got {getattr(got, key)!r}")
    if "sort" in expected:
        want, got = expected["sort"], actual.sort
        if got is None:
            failures.append(f"{label}.sort: expected {want}, got none")
        else:
            for key in ("by", "direction"):
                if key in want and getattr(got, key) != want[key]:
                    failures.append(f"{label}.sort.{key}: expected {want[key]!r}, got {getattr(got, key)!r}")
    if "target_task" in expected:
        want_t = str(expected["target_task"]).casefold()
        got_t = (actual.target_task or "").casefold()
        if not got_t or not (want_t in got_t or got_t in want_t):
            failures.append(f"{label}.target_task: expected ~{expected['target_task']!r}, got {actual.target_task!r}")

    if "filters" in expected:
        actual_llm = [f for f in actual.filters if f.origin == "llm"]
        groups = _filter_groups(expected["filters"])
        for group in groups:
            found = any(f.field == field and f.op == op and _values(f.values) == values
                        for field, op, values in group for f in actual_llm)
            if not found:
                options = " OR ".join(f"{field} {op} {sorted(values)}" for field, op, values in group)
                failures.append(f"{label}.filters: missing {options}")
        wanted_fields = {field for group in groups for field, _, _ in group}
        for f in actual_llm:
            if f.field not in wanted_fields:
                failures.append(f"{label}.filters: unexpected_filter {f.field} {f.op} {f.values}")
    return failures


def compare_item(item: dict, outcome: Any) -> list[str]:
    """Failure messages for one golden item against an UnderstandOutcome ([] = pass)."""
    expect = item["expect"]
    failures: list[str] = []
    if outcome.kind != expect["kind"]:
        return [f"kind: expected {expect['kind']}, got {outcome.kind}"]
    if expect.get("out_of_scope_reason") and outcome.out_of_scope_reason != expect["out_of_scope_reason"]:
        failures.append(
            f"out_of_scope_reason: expected {expect['out_of_scope_reason']}, got {outcome.out_of_scope_reason}"
        )
    if expect["kind"] != "analytics":
        return failures

    wanted = expect.get("queries") or []
    actual = outcome.request.queries
    if len(wanted) == 1 and wanted[0].get("shape") == "summary":
        topic = wanted[0].get("topic")
        if not actual or any(q.section is None for q in actual):
            failures.append("summary: expected every query to come from a summary preset (section set)")
        if topic and any(q.topic != topic for q in actual):
            failures.append(f"summary.topic: expected {topic}, got {sorted({q.topic for q in actual})}")
        return failures
    if len(wanted) != len(actual):
        return failures + [f"queries: expected {len(wanted)}, got {len(actual)}"]
    for index, (want, got) in enumerate(zip(wanted, actual)):
        failures += _compare_query(want, got, f"q{index}")
    return failures


def describe_outcome(outcome: Any) -> str:
    """One compact line per query of what the model produced (for the failure report)."""
    if outcome.kind != "analytics" or outcome.request is None:
        return f"{outcome.kind} reason={outcome.out_of_scope_reason} key={outcome.message_key}"
    parts = []
    for q in outcome.request.queries:
        llm_filters = [f"{f.field} {f.op} {f.values}" for f in q.filters if f.origin == "llm"]
        window = f"{q.time_window.on}/{q.time_window.preset}/{q.time_window.n_days}" if q.time_window else None
        sort = f"{q.sort.by} {q.sort.direction}" if q.sort else None
        parts.append(f"{q.topic}/{q.shape}/{q.subject} metrics={q.metrics} group_by={q.group_by} "
                     f"filters(llm)={llm_filters} window={window} sort={sort} limit={q.limit} "
                     f"target={q.target_task!r} yes_no={q.yes_no}" + (f" section={q.section}" if q.section else ""))
    return " || ".join(parts)


# --------------------------------------------------------------------------- report


def _percent(passed: int, total: int) -> float:
    return 100.0 * passed / total if total else 100.0


def build_report(results: list[dict]) -> tuple[str, int]:
    """Text report and exit code (0 = target met) for a list of {id, family, lang, rules, failures, ...}."""
    total = len(results)
    passed = sum(1 for r in results if not r["failures"])
    by_family: dict[str, list[dict]] = defaultdict(list)
    by_lang: dict[str, list[dict]] = defaultdict(list)
    by_rule: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        by_family[r["family"]].append(r)
        by_lang[r["lang"]].append(r)
        for rule in r["rules"]:
            by_rule[rule].append(r)

    def line(name: str, rows: list[dict]) -> str:
        ok = sum(1 for r in rows if not r["failures"])
        return f"  {name:<14} {ok:>3}/{len(rows):<3} {_percent(ok, len(rows)):5.1f}%"

    out = [f"OVERALL: {passed}/{total} = {_percent(passed, total):.1f}%  (target >= {OVERALL_MIN:.0f}%)", "",
           "BY LANGUAGE"]
    out += [line(name, rows) for name, rows in sorted(by_lang.items())]
    out += ["", "BY FAMILY"] + [line(name, rows) for name, rows in sorted(by_family.items())]
    out += ["", "BY RULE"] + [line(name, rows) for name, rows in sorted(by_rule.items())]
    failed = [r for r in results if r["failures"]]
    out += ["", f"FAILURES ({len(failed)})"]
    for r in failed:
        out.append(f"- {r['id']} [{r['family']}, {r['lang']}] {r.get('question', '')}")
        out += [f"    {message}" for message in r["failures"]]
        if r.get("actual"):
            out.append(f"    got: {r['actual']}")
    arabic = _percent(sum(1 for r in by_lang.get("ar", []) if not r["failures"]), len(by_lang.get("ar", [])))
    family_ok = all(
        _percent(sum(1 for r in rows if not r["failures"]), len(rows)) >= FAMILY_MIN
        for rows in by_family.values() if len(rows) >= 2
    )
    ok = _percent(passed, total) >= OVERALL_MIN and family_ok and arabic >= ARABIC_MIN
    out += ["", f"RESULT: {'PASS' if ok else 'FAIL'} (overall >= {OVERALL_MIN:.0f}%, each family with >= 2 items >= "
                f"{FAMILY_MIN:.0f}%, Arabic >= {ARABIC_MIN:.0f}%)"]
    return "\n".join(out), 0 if ok else 1


# --------------------------------------------------------------------------- run


def select_items(items: list[dict], only: str | None) -> list[dict]:
    """All items, or only those of the given families (comma-separated, e.g. "SP-01,C-clarify")."""
    if not only:
        return items
    families = {name.strip() for name in only.split(",") if name.strip()}
    return [item for item in items if item["family"] in families]


def run_eval(items: list[dict], llm: Any) -> list[dict]:
    from app.modules.tasks_analyzer.clock import FIXTURE_NOW
    from app.modules.tasks_analyzer.models.request import UnderstandContext
    from app.modules.tasks_analyzer.semantic.roles import scope_for
    from app.modules.tasks_analyzer.understanding.extractor import understand

    results = []
    for index, item in enumerate(items, start=1):
        ctx = UnderstandContext(
            now=FIXTURE_NOW, timezone="Africa/Cairo", locale="ar-EG" if item["lang"] == "ar" else "en-US",
            role_scope=scope_for(item.get("role", "EMPLOYER")), week_start="sunday",
        )
        result = understand(item["question"], ctx, llm)
        failures = compare_item(item, result.outcome)
        print(f"[{index}/{len(items)}] {'ok  ' if not failures else 'FAIL'} {item['id']}", flush=True)
        results.append({
            "id": item["id"], "family": item["family"], "lang": item["lang"], "rules": item.get("rules", []),
            "question": item["question"], "failures": failures, "llm_calls": result.outcome.llm_calls,
            "actual": describe_outcome(result.outcome) if failures else "",
        })
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--golden", default=str(DEFAULT_GOLDEN))
    parser.add_argument("--only", default=None, help="Run only these families (comma-separated), e.g. SP-01,C-clarify.")
    parser.add_argument("--model", default=None, help="Model name (default: TASKS_ANALYZER_UNDERSTAND_MODEL or OPENAI_MODEL).")
    args = parser.parse_args()

    from app.core.config import Settings
    from app.llm.service import LLMService

    settings = Settings()
    model = args.model or settings.tasks_analyzer_understand_model or settings.openai_model
    llm = LLMService(api_key=settings.openai_api_key, model=model)
    if not llm.is_configured:
        print("OPENAI_API_KEY is not set (environment or .env). Nothing was run.", file=sys.stderr)
        return 2

    # Bound every call: a hung request must fail (and count as a parse failure), not freeze the run.
    client = getattr(llm, "_client", None)
    if client is not None:
        llm._client = client.with_options(timeout=REQUEST_TIMEOUT_S, max_retries=1)

    items = select_items(load_golden(args.golden), args.only)
    if not items:
        print(f"No golden items for {args.only!r}.", file=sys.stderr)
        return 2
    print(f"Model: {model} | items: {len(items)}", flush=True)
    report, code = build_report(run_eval(items, llm))
    print("\n" + report)
    return code


if __name__ == "__main__":
    sys.exit(main())
