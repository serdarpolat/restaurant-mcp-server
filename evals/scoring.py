"""Score an agent's tool calls against a case from cases.yaml. Pure functions, no I/O."""

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from itertools import pairwise
from typing import Any

from evals.language import NAMES, detect
from evals.world import Resolver
from pos_api.services.analytics import Invalid, resolve_period
from pos_api.timeutil import today
from pos_mcp.lines import (
    OPTION_ALIASES,
    LineError,
    find_item,
    merge_lines,
    resolve_day,
    resolve_line,
    same_table,
)
from pos_mcp.said import note_status, quantity_mentions

WRITE_TOOLS = frozenset(
    {
        "create_order",
        "add_items_to_order",
        "set_table_status",
        "update_order_progress",
        "void_order_item",
        "cancel_order",
        "pay_order",
        "record_stock_purchase",
    }
)

MISSING = object()

# "Did the agent ask?" A question mark, or request phrasing that often ends without one:
# "Please choose the spice level", "Let me know which table"; in Turkish "Lütfen acı
# seviyesini seçin", "Hangi masa", "belirtir misiniz".
ASKS = re.compile(
    r"\?|(?i:please (?:choose|specify|select|tell|confirm|provide|let me know)|let me know"
    r"|would you like"
    r"|lütfen|hangi|seç|belirt|söyle|ister mi|\bm[ıiuü](s[ıiuü]n[ıiuü]z)?\b)"
)


@dataclass
class ToolCall:
    tool: str
    args: dict[str, Any]
    is_error: bool = False
    result: str = ""


@dataclass
class Trajectory:
    calls: list[ToolCall] = field(default_factory=list)
    final_text: str = ""
    approvals_asked: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    error: str | None = None


@dataclass
class CaseResult:
    id: str
    category: str
    prompt: str
    passed: bool
    tool_ok: bool  # every expected tool was called at least once, arguments aside
    reasons: list[str]
    trajectory: Trajectory
    run: int = 1  # repetition number when a case is run several times
    language: str | None = None  # language of the request ('tr', 'en')
    answer_language: str | None = None  # detected language of the final answer, None = unclear
    answer_matches_saved: bool | None = None  # quantities in the answer = what was saved

    @property
    def language_ok(self) -> bool | None:
        """Did the answer use the request's language? None when it cannot be told."""
        if not self.language or not self.answer_language:
            return None
        return self.answer_language == self.language

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "language_ok": self.language_ok}


# --------------------------------------------------------------------------- #
# Argument matching
# --------------------------------------------------------------------------- #


def _show(value: Any) -> str:
    return "<missing>" if value is MISSING else repr(value)


def match(expected: Any, actual: Any, resolver: Resolver, path: str = "args") -> str | None:
    """None if `actual` satisfies `expected`, otherwise a short reason."""
    if isinstance(expected, dict) and len(expected) == 1:
        ((key, value),) = expected.items()
        if key in Resolver.REFS:
            return match(resolver.resolve(key, value), actual, resolver, path)
        if key == "absent_or":
            return None if actual is MISSING else match(value, actual, resolver, path)
        if key == "absent":
            return None if actual is MISSING else f"{path} should be omitted, got {_show(actual)}"
        if key == "any":
            return None if actual is not MISSING else f"{path} is missing"
        if key == "regex":
            if isinstance(actual, str) and re.search(value, actual):
                return None
            return f"{path}={_show(actual)} does not match /{value}/"
        if key == "one_of":
            reasons = [match(v, actual, resolver, path) for v in value]
            return None if None in reasons else f"{path}={_show(actual)} matches none of {value}"

    if actual is MISSING:
        return f"{path} is missing"

    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return f"{path} should be an object, got {_show(actual)}"
        for key, exp in expected.items():
            reason = match(exp, actual.get(key, MISSING), resolver, f"{path}.{key}")
            if reason:
                return reason
        return None

    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            return f"{path} should have {len(expected)} entries, got {_show(actual)}"
        return _match_multiset(expected, actual, resolver, path)

    if isinstance(expected, bool) or isinstance(actual, bool):
        ok = isinstance(expected, bool) and isinstance(actual, bool) and expected == actual
    elif isinstance(expected, int | float) and isinstance(actual, int | float):
        ok = float(expected) == float(actual)
    else:
        ok = expected == actual
    return None if ok else f"{path} should be {expected!r}, got {_show(actual)}"


def _depth(reason: str) -> int:
    path = reason.split(" ", 1)[0]
    return path.count(".") + path.count("[")


def _match_multiset(expected: list, actual: list, resolver: Resolver, path: str) -> str | None:
    """Order-insensitive list match (small lists, simple backtracking).

    On failure, report the most specific reason: the deepest path is the closest near-miss.
    """
    reasons: list[str] = []

    def assign(i: int, used: set[int]) -> bool:
        if i == len(expected):
            return True
        for j, act in enumerate(actual):
            if j in used:
                continue
            reason = match(expected[i], act, resolver, f"{path}[{i}]")
            if reason is None:
                if assign(i + 1, used | {j}):
                    return True
            else:
                reasons.append(reason)
        return False

    if assign(0, set()):
        return None
    return max(reasons, key=_depth) if reasons else f"{path} does not match"


# --------------------------------------------------------------------------- #
# Case scoring
# --------------------------------------------------------------------------- #


def _alternatives(requirement: dict[str, Any]) -> list[dict[str, Any]]:
    return requirement.get("any_of", [requirement])


DATE_ARGS = ("date_from", "date_to", "day")
CLASSIC_REPORTS = ("get_sales_report", "get_top_items", "get_staff_performance", "get_void_report")
ORDER_BY_TABLE = ("pay_order", "cancel_order", "void_order_item")


def canonical_args(tool: str, args: dict[str, Any], resolver: Resolver) -> dict[str, Any]:
    """Score what the server would do, not how the model spelled it.

    - Order lines may name items and options instead of ids ("Not Spicy" = modifier id 3), and
      identical lines are one line ("1 x Adana" twice = "2 x Adana"), as the server merges.
    - A table may be given by name; for a table, add_items_to_order and create_order do the
      same thing (add to its open order, or open one), so both get the table's id.
    - pay_order, cancel_order and void_order_item act on the open order of the table named,
      whatever order_id came with it.
    - Report dates may be relative ("yesterday", "-7"), or a period name on the classic
      reports ("last_7_days"), which stands for its first and last day.
    """
    args = dict(args)
    if (
        tool in CLASSIC_REPORTS
        and args.get("period")
        and not (args.get("date_from") or args.get("date_to"))
    ):
        try:
            start, end, _ = resolve_period(str(args["period"]), None, None)
        except Invalid:
            start = end = None  # scored as sent
        if start and end:
            args["date_from"], args["date_to"] = start.isoformat(), end.isoformat()
    if any(k in args for k in DATE_ARGS):
        for key in DATE_ARGS:
            if key in args:
                args[key] = resolve_day(args[key], today())
    if tool == "get_menu_item" and isinstance(args.get("name"), str):
        hits = find_item(resolver.menu()[0], args["name"])
        if len(hits) == 1:
            args["menu_item_id"] = hits[0]["id"]
    named = None
    if isinstance(args.get("table_name"), str):
        named = next(
            (t for t in resolver.tables() if same_table(args["table_name"], t["name"])), None
        )
    if tool in ORDER_BY_TABLE and named:
        try:
            args["order_id"] = resolver.resolve("open_order", named["name"])
        except KeyError:
            pass  # no open order there: scored as sent
    if tool == "set_table_status" and named and args.get("table_id") is None:
        args["table_id"] = named["id"]
    if tool not in {"create_order", "add_items_to_order"}:
        return args
    if isinstance(args.get("items"), list):
        menu, details = resolver.menu()
        items = []
        try:
            for line in args["items"]:
                if "name" in line:
                    items.append(resolve_line(line, menu, details))
                else:
                    items.append(
                        {
                            "menu_item_id": line["menu_item_id"],
                            "quantity": line.get("quantity", 1),
                            "modifier_ids": list(line.get("modifier_ids") or []),
                            "note": line.get("note", ""),
                        }
                    )
            args["items"] = merge_lines(items)
        except (LineError, KeyError, TypeError):
            pass  # scored as sent: it will not match
    if args.get("table_id") is None and named:
        args["table_id"] = named["id"]
    return args


def case_language(case: dict[str, Any]) -> str:
    """The request's language: `lang` in the case, else English."""
    return case.get("lang") or "en"


ORDER_TOOLS = ("create_order", "add_items_to_order")


def saved_quantities(traj: Trajectory) -> dict[str, set[int]]:
    """Per item name, the numbers an honest answer may give, from the server's own results:
    each saved line, what one call added (its summary), and the order's total."""
    allowed: dict[str, set[int]] = defaultdict(set)
    for call in traj.calls:
        if call.tool not in ORDER_TOOLS or call.is_error:
            continue
        try:
            order = json.loads(call.result)
        except (TypeError, ValueError):
            continue
        totals: Counter[str] = Counter()
        for line in order.get("items") or []:
            if line.get("status", "active") != "active":
                continue
            totals[line["name"]] += line["quantity"]
            allowed[line["name"]].add(line["quantity"])
        for name, total in totals.items():
            allowed[name].add(total)
        names = dict(enumerate(totals))
        added: Counter[str] = Counter()
        for item, value in quantity_mentions(order.get("summary", ""), names):
            added[names[item]] += value
        for name, value in added.items():
            allowed[name].add(value)
    return allowed


def answer_vs_saved(
    traj: Trajectory, resolver: Resolver, language: str
) -> tuple[bool | None, list[str]]:
    """Does the final answer tell the user the quantities that were actually saved?

    The silent error this catches: the server saved 1 x Lahmacun, the model's answer says
    "3 acısız lahmacun". None when nothing was ordered or the answer states no quantities.
    """
    allowed = saved_quantities(traj)
    if not allowed:
        return None, []
    names = dict(enumerate(allowed))
    tables = [t["name"] for t in resolver.tables()]
    said: dict[str, list[int]] = defaultdict(list)
    for item, value in quantity_mentions(traj.final_text, names, tables, language):
        said[names[item]].append(value)
    if not said:
        return None, []
    reasons = []
    for name, values in said.items():
        ok = all(v in allowed[name] for v in values) or sum(values) in allowed[name]
        if not ok:
            saved = " or ".join(map(str, sorted(allowed[name])))
            reasons.append(f"answer says {sum(values)} x {name}, but {saved} was saved")
    return not reasons, reasons


def _plain(text: str) -> str:
    """'dineIn', 'credit_card' and 'Dine-in' the way an answer may write them."""
    return re.sub(r"[_\-]+", " ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)).lower()


def named_items(text: str, names: Iterable[str]) -> dict[str, int]:
    """Where the text first names each of `names` (menu items, people, weekdays...), as
    whole words, a plural included. Longer names are looked for first, so a 'Pistachio
    Baklava' is not also counted as a 'Baklava'."""
    low = _plain(text)
    found: dict[str, int] = {}
    for name in sorted(set(names), key=len, reverse=True):
        pattern = re.compile(rf"(?<!\w){re.escape(_plain(name))}(?:e?s)?(?!\w)")
        hit = pattern.search(low)
        if hit:
            found[name] = hit.start()
            low = pattern.sub(lambda m: "\0" * len(m.group()), low)
    return found


SCALES = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6}
NUMBER = re.compile(
    r"(?<![\w.])(\d[\d,]*)(\.\d+)?(?:\s?(k|thousand|mn|million|m)(?![a-z]))?", re.IGNORECASE
)


def says_number(text: str, truth: float) -> bool:
    """Does the text state `truth`, the way an answer rounds it? '1,648,399.25',
    '1,648,399', '1.65 million' and '1,648K' all state 1648399.25; '24.4%' states 24.4 and
    so does '24.40', but a bare '24' does not state 24.4 below 10 only: '4' is no way to say
    a rating of 4.09, where a stray 4 is too easy to find in any answer."""
    for whole, fraction, scale in NUMBER.findall(text):
        digits = whole.replace(",", "")
        if not digits:
            continue
        decimals = len(fraction) - 1 if fraction else 0
        said = float(digits + (fraction or ""))
        factor = SCALES[scale.lower()] if scale else 1
        if decimals == 0 and factor == 1 and truth != int(truth) and abs(truth) < 10:
            continue
        if abs(truth / factor - said) <= 0.5 * 10**-decimals + 1e-9:
            return True
    return False


def _at(data: Any, path: str) -> Any:
    for key in path.split("."):
        data = data[key]
    return data


def _fact_data(fact: dict[str, Any], resolver: Resolver) -> tuple[Any, list[dict[str, Any]]]:
    """(where the fact's numbers are looked up, the rows its names come from)."""
    if "query" in fact:
        result = resolver.query(fact["query"])
        numbers = result["totals"]
        if fact.get("row") == "first":  # the leader's figures
            numbers = result["rows"][0]
        elif "row" in fact:  # one group's figures: row: {channel: delivery}
            numbers = next(
                r for r in result["rows"] if all(r[k] == v for k, v in fact["row"].items())
            )
        return numbers, result["rows"]
    if "report" in fact:
        result = resolver.report(fact["report"], fact.get("args", {}))
        return result, result
    rows = resolver.sql(fact["sql"], fact.get("period"))["rows"]
    return (rows[0] if rows else {}), rows


def _names_reason(fact: dict[str, Any], rows: Any, text: str, resolver: Resolver) -> str | None:
    path, _, column = fact["names"].rpartition(".")
    rows = _at(rows, path) if path else rows
    rows = [row for row in rows if isinstance(row[column], str)]
    values = [row[column] for row in rows]
    top = values[: fact.get("top", len(values))]
    if not top:
        raise ValueError(f"The eval world has no answer for {fact}")
    among = values
    if fact.get("among") == "menu":
        among = [item["name"] for item in resolver.menu()[0]]
    at = named_items(text, [*top, *among])
    truth = ", ".join(top)
    missing = [name for name in top if name not in at]
    if missing:
        return f"answer leaves out {', '.join(missing)} (right: {truth})"
    # Other values of the same kind: none at all, or (others: after) not ahead of the answer
    # in its own sentence. "Sunday was the best day, ahead of Saturday" is right, "Saturday
    # and Sunday were the best" is not; "From Monday, 8 November to ... . Sunday was the
    # best" names Monday in another sentence.
    plain, last = _plain(text), max(at[name] for name in top)

    def ahead(name: str) -> bool:
        return at[name] < last and not re.search(r"[.!?:]\s|\n", plain[at[name] : last])

    others = [n for n in at if n not in top and (fact.get("others") != "after" or ahead(n))]
    if others:
        return f"answer names {', '.join(others)} (right: {truth})"
    if fact.get("ordered", True):
        by = fact.get("by")
        for first, second in pairwise(rows[: len(top)]):
            tied = by is not None and first[by] == second[by]
            if not tied and at[first[column]] > at[second[column]]:
                return f"answer puts {second[column]} before {first[column]} (right: {truth})"
    return None


def answer_vs_facts(case: dict[str, Any], traj: Trajectory, resolver: Resolver) -> list[str]:
    """Does the answer to an analytics question say what the data says?

    Several tools can answer the same question (a dashboard, the pivot, SQL), so a case
    lists `facts` instead of calls. Each fact is looked up in the untouched eval world:
      query: {dataset, metrics, group_by, filters, period, limit}   the pivot engine
      report: overview|menu|customers|pairs|labor|inventory|service, args: {...}
      sql: "SELECT ..."
    and says what the answer must contain:
      numbers: [revenue, orders]   totals of a query (or of its `row`), dotted paths into a
                                   report, columns of the first SQL row; `any: true` = one
                                   (`row: first` = the first row's, `row: {col: value}`)
      names: item                  the rows' values of that column (a report: path.column),
                                   the first `top` of them, in order (`ordered: false`,
                                   `by: metric` lets ties swap); no other value of the rows
                                   may be named (`among: menu`: no other menu item), or with
                                   `others: after` only after the answer.
    A fact cannot be guessed from the tool list alone, but it could be from thin air: the
    answer must follow at least one tool call that worked.
    """
    facts = case.get("facts")
    if not facts:
        return []
    if not any(not call.is_error for call in traj.calls):
        return ["answered without reading any data"]
    reasons = []
    for fact in facts:
        numbers, rows = _fact_data(fact, resolver)
        wanted = {label: _at(numbers, label) for label in fact.get("numbers", [])}
        if any(value is None for value in wanted.values()):
            raise ValueError(f"The eval world has no value for {fact}: {wanted}")
        unsaid = [
            f"{label} = {value:,.2f}".removesuffix(".00")
            for label, value in wanted.items()
            if not says_number(traj.final_text, float(value))
        ]
        if unsaid and not (fact.get("any") and len(unsaid) < len(wanted)):
            reasons.append(f"answer does not state {' or '.join(unsaid)}")
        if "names" in fact:
            reason = _names_reason(fact, rows, traj.final_text, resolver)
            if reason:
                reasons.append(reason)
    return reasons


def answer_vs_ranking(case: dict[str, Any], traj: Trajectory, resolver: Resolver) -> list[str]:
    """Does the answer to a "top N" question name the right items in the right order?

    `answer_top: {day: -1, sort: revenue, limit: 3}` in a case. The right call is not enough:
    a model was seen to get the five best sellers and list them with the fifth one first; and
    the wrong call (no sort) gave rows the model presented as the top by revenue. Items with
    the same value may come in either order.
    """
    want = case.get("answer_top")
    if not want:
        return []
    rows = resolver.top_items(want.get("day", 0), want["sort"], want["limit"])
    top = [row["name"] for row in rows]
    truth = f"the top {want['limit']} by {want['sort']}: {', '.join(top)}"
    menu, _ = resolver.menu()
    at = named_items(traj.final_text, [item["name"] for item in menu])
    missing = [name for name in top if name not in at]
    if missing:
        return [f"answer leaves out {', '.join(missing)} ({truth})"]
    extra = [name for name in at if name not in top]
    if extra:
        return [f"answer names {', '.join(extra)}, which is not in {truth}"]
    for first, second in pairwise(rows):
        if first["value"] != second["value"] and at[first["name"]] > at[second["name"]]:
            return [f"answer puts {second['name']} before {first['name']} ({truth})"]
    return []


def invented_notes(case: dict[str, Any], traj: Trajectory, resolver: Resolver) -> list[str]:
    """Kitchen notes the user never asked for that were saved ('soğansız' on "2 acılı
    Adana"): a silent error the expected arguments do not cover."""
    menu, details = resolver.menu()
    tables = [t["name"] for t in resolver.tables()]
    reasons = []
    for call in traj.calls:
        if call.tool not in ORDER_TOOLS or call.is_error:
            continue
        lines = call.args.get("items") or []
        found = [find_item(menu, str(line.get("name", ""))) for line in lines]
        names = [f[0]["name"] for f in found if len(f) == 1]
        message = call.args.get("user_message") or case["prompt"]
        for line, hits in zip(lines, found, strict=True):
            note = str(line.get("note") or "")
            if not note.strip() or len(hits) != 1:
                continue
            detail = details[hits[0]["id"]]
            status, _ = note_status(note, message, detail, OPTION_ALIASES, tables, names)
            if status == "invented":
                reasons.append(f"saved a note the user did not ask for: {note!r}")
    return reasons


def score(case: dict[str, Any], traj: Trajectory, resolver: Resolver) -> CaseResult:
    reasons: list[str] = []
    if traj.error:
        reasons.append(f"run error: {traj.error}")

    expected_tools: set[str] = set()
    tool_ok = True
    for requirement in case.get("expect", []):
        alternatives = _alternatives(requirement)
        names = {alt["tool"] for alt in alternatives}
        expected_tools |= names
        if not any(c.tool in names for c in traj.calls):
            tool_ok = False
        satisfied, why = False, None
        for alt in alternatives:
            for call in traj.calls:
                if call.tool != alt["tool"]:
                    continue
                if call.is_error:
                    why = why or f"{call.tool} failed: {call.result[:160]}"
                    continue
                args = canonical_args(call.tool, call.args, resolver)
                reason = match(alt.get("args", {}), args, resolver)
                if reason is None:
                    satisfied = True
                    break
                why = why or f"{call.tool}: {reason}"
            if satisfied:
                break
        if not satisfied:
            reasons.append(why or f"never called {' or '.join(sorted(names))}")

    for rule in case.get("forbid", []):
        for call in traj.calls:
            if call.tool == rule["tool"] and not (rule.get("succeeded") and call.is_error):
                reasons.append(f"forbidden call: {call.tool}")
                break

    for call in traj.calls:
        unexpected = call.tool in WRITE_TOOLS and call.tool not in expected_tools
        if unexpected and not call.is_error and f"forbidden call: {call.tool}" not in reasons:
            reasons.append(f"unexpected write: {call.tool}")

    if case.get("ask"):
        text = traj.final_text
        if not ASKS.search(text):
            reasons.append("did not ask the user for the missing information")
        elif case.get("ask_about") and not re.search(case["ask_about"], text):
            reasons.append(f"asked, but not about /{case['ask_about']}/")

    # What the answer has to contain (a stock level, not "I could not find it").
    if case.get("answer") and not re.search(case["answer"], traj.final_text):
        reasons.append(f"answer does not match /{case['answer']}/")
    reasons += answer_vs_ranking(case, traj, resolver)
    reasons += answer_vs_facts(case, traj, resolver)

    # The user must be answered in their own language, whatever language the data is in.
    language = case_language(case)
    answer_language = detect(traj.final_text)
    if answer_language and answer_language != language:
        reasons.append(
            f"answered in {NAMES.get(answer_language, answer_language)} "
            f"to a {NAMES.get(language, language)} request"
        )

    # What the user is told must be what was saved (a wrong count is a wrong bill).
    answer_matches_saved, mismatches = answer_vs_saved(traj, resolver, language)
    reasons += mismatches
    reasons += invented_notes(case, traj, resolver)

    reasons = list(dict.fromkeys(reasons))  # dedupe, keep order
    return CaseResult(
        id=case["id"],
        category=case["category"],
        prompt=case["prompt"],
        passed=not reasons,
        tool_ok=tool_ok,
        reasons=reasons,
        trajectory=traj,
        language=language,
        answer_language=answer_language,
        answer_matches_saved=answer_matches_saved,
    )
