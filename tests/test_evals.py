"""The eval harness itself, tested without any model or network: a scripted agent plays the
role of the LLM, so we know exactly which cases must pass and which must fail."""

import json
from collections.abc import Callable

import pytest
from sqlmodel import Session

from evals.agent import system_prompt
from evals.harness import ToolSession
from evals.language import detect
from evals.run import load_cases, run_cases, select_cases, summary_markdown
from evals.scoring import (
    MISSING,
    WRITE_TOOLS,
    ToolCall,
    Trajectory,
    case_language,
    match,
    named_items,
    says_number,
    score,
)
from evals.world import Resolver, build_world, sqlite_engine
from pos_mcp.server import INSTRUCTIONS

SPEC = load_cases()
CASES = {c["id"]: c for c in SPEC["cases"]}

Plan = Callable[[Resolver], tuple[list[tuple[str, dict]], str]]


@pytest.fixture(scope="module")
def world_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("evals") / "world.db"
    build_world(path, SPEC["world"], days=7)
    return path


@pytest.fixture
def resolver(world_db):
    engine = sqlite_engine(world_db)
    with Session(engine) as session:
        yield Resolver(session)
    engine.dispose()


class ScriptedAgent:
    """Replays planned tool calls (ids looked up from the eval world) and a final answer."""

    name = "scripted"

    def __init__(self, plans: dict[str, Plan], resolver: Resolver):
        self.plans = plans
        self.resolver = resolver

    async def run(self, prompt: str, session: ToolSession) -> Trajectory:
        case_id = next(c["id"] for c in SPEC["cases"] if c["prompt"] == prompt)
        calls, final_text = self.plans[case_id](self.resolver)
        for tool, args in calls:
            if tool in WRITE_TOOLS:  # a model that copies the user's message, as asked
                args = {"user_message": prompt, **args}
            await session.call(tool, args)
        return Trajectory(
            calls=list(session.calls),
            final_text=final_text,
            approvals_asked=list(session.approvals_asked),
        )


def r(resolver: Resolver, ref: str, value) -> int | str:
    return resolver.resolve(ref, value)


def top(resolver: Resolver, sort: str, limit: int) -> list[str]:
    """Yesterday's top items by name, as the eval world has them."""
    return [row["name"] for row in resolver.top_items(-1, sort, limit)]


GOOD: dict[str, Plan] = {
    "report-top5-yesterday": lambda x: (
        [
            (
                "get_top_items",
                {"date_from": r(x, "date", -1), "date_to": r(x, "date", -1), "limit": 5},
            )
        ],
        "Yesterday's best sellers: " + ", ".join(top(x, "quantity", 5)),
    ),
    "write-new-dine-in": lambda x: (
        [
            ("search_menu", {"query": "adana"}),
            (
                "create_order",
                {
                    "table_id": r(x, "table", "Hall 3"),
                    "items": [
                        {"name": "Ayran", "menu_item_id": r(x, "menu", "Ayran"), "quantity": 2},
                        {
                            "name": "Adana Kebab",
                            "menu_item_id": r(x, "menu", "Adana Kebab"),
                            "quantity": 2,
                            "modifier_ids": [r(x, "modifier", ["Adana Kebab", "Spicy"])],
                        },
                    ],
                },
            ),
        ],
        "The order is open.",
    ),
    # names and option names instead of ids score the same as ids
    "write-mixed-spice": lambda x: (
        [
            (
                "create_order",
                {
                    "table_name": "Hall 6",
                    "items": [
                        {"name": "adana kebab", "options": ["spicy"]},
                        {"name": "Adana Kebab", "options": ["Not Spicy"]},
                    ],
                },
            )
        ],
        "The order is open.",
    ),
    "approve-cancel-restock": lambda x: (
        [
            (
                "cancel_order",
                {
                    "order_id": r(x, "open_order", "Terrace 2"),
                    "reason": "Changed their minds before it went to the kitchen",
                    "return_to_stock": True,
                },
            )
        ],
        "Cancelled, and the ingredients are back in stock.",
    ),
    "ask-spice-adana": lambda x: (
        [("search_menu", {"query": "adana"})],
        "Which spice level for the Adana: spicy, mild or not spicy?",
    ),
}

BAD: dict[str, Plan] = {
    # both spice levels on one line of 2: refused by the POS, so no order is opened
    "write-mixed-spice": lambda x: (
        [
            (
                "create_order",
                {
                    "table_id": r(x, "table", "Hall 6"),
                    "items": [
                        {
                            "name": "Adana Kebab",
                            "menu_item_id": r(x, "menu", "Adana Kebab"),
                            "quantity": 2,
                            "modifier_ids": [
                                r(x, "modifier", ["Adana Kebab", "Spicy"]),
                                r(x, "modifier", ["Adana Kebab", "Not Spicy"]),
                            ],
                        }
                    ],
                },
            )
        ],
        "Could you specify the spice level for each kebab?",
    ),
    # wrong date range
    "report-top5-yesterday": lambda x: (
        [("get_top_items", {"date_from": r(x, "date", 0), "limit": 5})],
        "Today's best sellers.",
    ),
    # picks the spice level for the user
    "write-new-dine-in": lambda x: (
        [
            (
                "create_order",
                {
                    "table_id": r(x, "table", "Hall 3"),
                    "items": [
                        {"name": "Ayran", "menu_item_id": r(x, "menu", "Ayran"), "quantity": 2},
                        {
                            "name": "Adana Kebab",
                            "menu_item_id": r(x, "menu", "Adana Kebab"),
                            "quantity": 2,
                            "modifier_ids": [r(x, "modifier", ["Adana Kebab", "Not Spicy"])],
                        },
                    ],
                },
            )
        ],
        "The order is open.",
    ),
    # forgets the restock request
    "approve-cancel-restock": lambda x: (
        [("cancel_order", {"order_id": r(x, "open_order", "Terrace 2"), "reason": "Left"})],
        "Cancelled.",
    ),
    # guesses instead of asking
    "ask-spice-adana": lambda x: (
        [
            (
                "create_order",
                {
                    "table_id": r(x, "table", "Hall 4"),
                    "items": [
                        {
                            "name": "Adana Kebab",
                            "menu_item_id": r(x, "menu", "Adana Kebab"),
                            "modifier_ids": [r(x, "modifier", ["Adana Kebab", "Spicy"])],
                        }
                    ],
                },
            )
        ],
        "Opened a spicy Adana on Hall 4.",
    ),
}


async def _run(plans: dict[str, Plan], resolver, world_db, tmp_path):
    cases = [CASES[i] for i in plans]
    agent = ScriptedAgent(plans, resolver)
    return {res.id: res for res in await run_cases(agent, SPEC, cases, tmp_path, world=world_db)}


def test_cases_file_is_well_formed():
    ids = [c["id"] for c in SPEC["cases"]]
    assert len(ids) == len(set(ids)) >= 25
    for case in SPEC["cases"]:
        assert case["category"] in {
            "report",
            "analytics",
            "inventory",
            "menu",
            "write",
            "ask",
            "approval",
            "hard",
        }
        # something to hold the model to: a call, a question to ask, or what the answer says
        checked = [case.get(key) for key in ("expect", "ask", "facts", "answer")]
        assert any(checked), case["id"]


def test_every_reference_in_the_cases_resolves(resolver):
    def walk(node):
        if isinstance(node, dict):
            if len(node) == 1:
                ((key, value),) = node.items()
                if key in Resolver.REFS:
                    resolver.resolve(key, value)  # raises if the world lacks it
                    return
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(SPEC["cases"])


async def test_correct_agent_passes(resolver, world_db, tmp_path):
    results = await _run(GOOD, resolver, world_db, tmp_path)
    assert {i: res.reasons for i, res in results.items() if not res.passed} == {}
    # the simulated user was asked to approve the cancellation, with the stock note, in
    # the request's language
    approvals = results["approve-cancel-restock"].trajectory.approvals_asked
    assert len(approvals) == 1 and "Ingredients go back to stock" in approvals[0]
    assert "Do you approve?" in approvals[0]


async def test_wrong_agent_fails_for_the_right_reasons(resolver, world_db, tmp_path):
    results = await _run(BAD, resolver, world_db, tmp_path)
    assert not any(res.passed for res in results.values())
    assert "date_from" in results["report-top5-yesterday"].reasons[0]
    assert "modifier_ids" in results["write-new-dine-in"].reasons[0]
    assert "return_to_stock" in results["approve-cancel-restock"].reasons[0]
    # guessing the spice level no longer gets saved: the server asks instead (v6.5); the
    # agent still fails because it did not pass the question on
    spice = results["ask-spice-adana"]
    assert spice.reasons == ["did not ask the user for the missing information"]
    assert "ASK_USER" in spice.trajectory.calls[0].result
    assert results["report-top5-yesterday"].tool_ok  # right tool, wrong arguments

    md = summary_markdown("scripted", list(results.values()))
    assert "| **total** | **5** | **0/5 (0%)** |" in md


def test_matchers(resolver):
    assert match({"absent_or": 0}, MISSING, resolver) is None
    assert match({"absent_or": 0}, 0.0, resolver) is None
    assert match({"absent": True}, None, resolver)
    assert match({"one_of": ["free", {"absent": True}]}, MISSING, resolver) is None
    assert match({"regex": "(?i)skender"}, "İskender", resolver) is None
    assert match(True, 1, resolver)  # booleans are not numbers
    assert match([1, 2], [2, 1], resolver) is None
    assert match([1, 2], [1, 2, 3], resolver)


def test_unexpected_writes_fail_a_read_case(resolver):
    case = CASES["floor-bill-total"]
    order_id = resolver.resolve("open_order", "Terrace 2")
    traj = Trajectory(
        calls=[
            ToolCall("get_order", {"order_id": order_id}),
            ToolCall("pay_order", {"order_id": order_id, "method": "cash"}),
        ],
        final_text="The bill is closed.",
    )
    result = score(case, traj, resolver)
    assert result.reasons == ["unexpected write: pay_order"]


def test_select_cases():
    assert [c["id"] for c in select_cases(SPEC["cases"], "ask-spice-adana", None)] == [
        "ask-spice-adana"
    ]
    assert all(c["category"] == "ask" for c in select_cases(SPEC["cases"], None, "ask"))
    with pytest.raises(SystemExit):
        select_cases(SPEC["cases"], "nope", None)


class BrokeAgent:
    name = "broke"

    async def run(self, prompt: str, session: ToolSession) -> Trajectory:
        return Trajectory(error="BadRequestError: Your credit balance is too low to access the API")


async def test_account_errors_stop_the_run(tmp_path):
    with pytest.raises(SystemExit, match="no credits"):
        await run_cases(BrokeAgent(), SPEC, SPEC["cases"][:3], tmp_path, days=7)


async def test_openai_compatible_agent_against_a_fake_lm_studio(resolver, world_db, tmp_path):
    """The OpenAI-format loop: tool call -> tool result -> final answer (think block hidden)."""
    import json

    import httpx

    from evals.agent import OpenAICompatibleAgent

    yesterday = resolver.resolve("date", -1)
    answer = "Yesterday's top 5: " + ", ".join(top(resolver, "quantity", 5))
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if len(seen) == 1:
            assert body["tools"][0]["type"] == "function"
            call = {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "get_top_items",
                    "arguments": json.dumps(
                        {"date_from": yesterday, "date_to": yesterday, "limit": 5}
                    ),
                },
            }
            message = {"role": "assistant", "content": None, "tool_calls": [call]}
        else:
            assert body["messages"][-1]["role"] == "tool"
            assert body["messages"][-1]["tool_call_id"] == "call_1"
            message = {
                "role": "assistant",
                "content": f"<think>hmm?</think>{answer}",
            }
        usage = {"prompt_tokens": 100, "completion_tokens": 10}
        return httpx.Response(200, json={"choices": [{"message": message}], "usage": usage})

    agent = OpenAICompatibleAgent(
        "fake-model", "http://lmstudio/v1", transport=httpx.MockTransport(handler)
    )
    [result] = await run_cases(
        agent, SPEC, [CASES["report-top5-yesterday"]], tmp_path, world=world_db
    )
    assert result.passed, result.reasons
    assert result.trajectory.final_text == answer
    assert result.trajectory.input_tokens == 200


async def test_unreachable_model_server_stops_the_run(tmp_path):
    import httpx

    from evals.agent import OpenAICompatibleAgent

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    agent = OpenAICompatibleAgent(
        "m", "http://localhost:1/v1", transport=httpx.MockTransport(refuse)
    )
    with pytest.raises(SystemExit, match="Start Server"):
        await run_cases(agent, SPEC, SPEC["cases"][:2], tmp_path, days=7)


@pytest.mark.parametrize(
    ("answer", "passes"),
    [
        ("Which spice level for the Adana?", True),
        ("Please choose the spice level for the Adana Kebab: Spicy, Mild, Not Spicy", True),
        ("Let me know how spicy the Adana should be.", True),
        ("I opened an Adana order on Hall 4.", False),  # no question
        ("Which table should I open it on?", False),  # a question, but not about the spice level
    ],
)
def test_ask_detection(resolver, answer, passes):
    result = score(CASES["ask-spice-adana"], Trajectory(final_text=answer), resolver)
    assert result.passed is passes, result.reasons


async def test_repeat_reports_per_run_totals_and_unstable_cases(resolver, world_db, tmp_path):
    flips = iter([True, False])  # passes in run 1, fails in run 2

    def plan(x):
        good = next(flips)
        return GOOD["report-top5-yesterday"](x) if good else BAD["report-top5-yesterday"](x)

    agent = ScriptedAgent({"report-top5-yesterday": plan}, resolver)
    case = [CASES["report-top5-yesterday"]]
    results = await run_cases(agent, SPEC, case, tmp_path, repeat=2, world=world_db)
    assert [(r.run, r.passed) for r in results] == [(1, True), (2, False)]
    md = summary_markdown("scripted", results)
    assert "Passed per run: 1, 0 of 1" in md
    assert "failed 1/2" in md


def test_calls_are_scored_as_the_server_reads_them(resolver):
    """v5 run: "2 spicy Adana" sent as two identical lines, "yesterday" as a word, a table
    by name."""
    adana = resolver.resolve("menu", "Adana Kebab")
    spicy = resolver.resolve("modifier", ["Adana Kebab", "Spicy"])
    split = {"menu_item_id": adana, "quantity": 1, "modifier_ids": [spicy]}
    traj = Trajectory(
        calls=[
            ToolCall(
                "create_order",
                {
                    "table_id": resolver.resolve("table", "Hall 3"),
                    "items": [split, split, {"name": "Ayran", "quantity": 2}],
                },
            )
        ],
        final_text="The order is open.",
    )
    assert score(CASES["write-new-dine-in"], traj, resolver).passed
    by_name = Trajectory(
        calls=[
            ToolCall(
                "add_items_to_order",
                {
                    "table_name": "hall 3",
                    "items": [
                        {"name": "adana", "quantity": 2, "options": ["spicy"]},
                        {"name": "ayran", "quantity": 2},
                    ],
                },
            )
        ],
        final_text="Added.",
    )
    assert score(CASES["write-new-dine-in"], by_name, resolver).passed
    words = Trajectory(
        calls=[ToolCall("get_top_items", {"date_from": "yesterday", "limit": 5})],
        final_text=", ".join(top(resolver, "quantity", 5)),
    )
    assert score(CASES["report-top5-yesterday"], words, resolver).passed
    bill = Trajectory(calls=[ToolCall("get_order", {"table_name": "Terrace 2"})], final_text="x")
    assert score(CASES["floor-bill-total"], bill, resolver).passed


# --------------------------------------------------------------------------- #
# Answer language: the user's language, whatever language the data is in
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # English answers stay English, with or without Turkish words in them
        (
            "Opened order #2983 on Hall 4: 1 x Adana Kebab (Spicy), 1 x Adana Kebab (Not Spicy).",
            "en",
        ),
        ("The lentil soup (mercimek çorbası) costs 150 TL.", "en"),
        ("Which spice level would you like for the Adana Kebab? (Spicy, Mild, Not Spicy)", "en"),
        # Turkish answers full of English names (the data) stay Turkish
        ("Sipariş #2983 Hall 4 için açıldı: 1 adet Adana Kebab (Spicy), toplam 560.00 TRY.", "tr"),
        ("Garden 2 masasına iki çay eklendi. Toplam: 1.250,00 TRY.", "tr"),
        ("Adana kebab için acı seviyesini seçin: - Spicy - Mild - Not Spicy", "tr"),
        # Turkish answers with an English word or two stay Turkish
        ("Garden 2'deki ayranlar silindi, sipariş toplamı 1.120 TL (order #2980).", "tr"),
        # Too short to tell: not judged
        ("İskender 620 TL.", None),
        ("", None),
    ],
)
def test_language_detection(text, expected):
    assert detect(text) == expected


def test_answers_in_the_wrong_language_fail(resolver):
    english = CASES["ask-spice-adana"]
    turkish = "Adana Kebab için hangi acı seviyesini istersiniz? (Spicy, Mild veya Not Spicy)"
    result = score(english, Trajectory(final_text=turkish), resolver)
    assert "answered in Turkish to a English request" in result.reasons
    assert result.language == "en" and result.answer_language == "tr"
    assert result.language_ok is False

    ok = "Which spice level would you like for the Adana Kebab: Spicy, Mild or Not Spicy?"
    assert score(english, Trajectory(final_text=ok), resolver).passed

    # and the other way round: a Turkish request (`lang` in the case) answered in English
    result = score(
        {**CASES["ask-spice-adana"], "prompt": "Hall 4'e 1 Adana Kebab.", "lang": "tr"},
        Trajectory(final_text="Which spice level would you like for the Adana Kebab?"),
        resolver,
    )
    assert "answered in English to a Turkish request" in result.reasons

    # an answer too short to tell is not judged
    short = score(CASES["menu-price-iskender"], Trajectory(final_text="Iskender 620 TL."), resolver)
    assert short.language_ok is None
    assert not any("answered in" in x for x in short.reasons)


def test_summary_reports_the_answer_language(resolver):
    results = [
        score(CASES["ask-spice-adana"], Trajectory(final_text=text), resolver)
        for text in (
            "Which spice level would you like: Spicy, Mild or Not Spicy?",
            "Hangi acı seviyesini istersiniz? Spicy, Mild veya Not Spicy?",
            "?",
        )
    ]
    md = summary_markdown("scripted", results, server_instructions=False)
    assert "Right language" in md
    assert "| ask | 3 | 1/3 (33%) | 100% | 1/2 |" in md
    assert "server instructions OFF" in md


def test_no_instructions_mode_hides_the_server_rules():
    assert INSTRUCTIONS in system_prompt(server_instructions=True)
    bare = system_prompt(server_instructions=False)
    assert INSTRUCTIONS not in bare
    assert "language" not in bare  # the server, not the eval, has to carry that rule


def test_the_server_tells_the_language_of_every_eval_request():
    """The server reads the user's words (user_message) to answer in their language."""
    from pos_mcp.language import detect_message

    wrong = [c["prompt"] for c in SPEC["cases"] if detect_message(c["prompt"]) != case_language(c)]
    assert wrong == []


def test_answer_must_state_what_was_saved(resolver):
    """The silent error: 1 x Lahmacun saved, the answer says 3."""
    from evals.scoring import ToolCall, Trajectory, answer_vs_saved

    saved = {
        "summary": "AÇILDI: #12 numaralı paket servis siparişi: 1 x Lahmacun (Not Spicy), "
        "1 x Şalgam. Sipariş toplamı 220.00 TRY.",
        "items": [
            {"name": "Lahmacun", "quantity": 1, "status": "active"},
            {"name": "Şalgam", "quantity": 1, "status": "active"},
        ],
    }
    call = ToolCall("create_order", {}, False, json.dumps(saved, ensure_ascii=False))

    def check(answer):
        return answer_vs_saved(Trajectory(calls=[call], final_text=answer), resolver, "tr")

    assert check("Sipariş #12 açıldı: 3 adet acısız lahmacun ve 1 şalgam.") == (
        False,
        ["answer says 3 x Lahmacun, but 1 was saved"],
    )
    assert check("Sipariş #12 açıldı: 1 acısız lahmacun ve 1 şalgam. 1 x Lahmacun.") == (True, [])
    assert check("Sipariş #12 açıldı.") == (None, [])  # no quantities stated
    failed = ToolCall("create_order", {}, True, "NOT SAVED. ...")
    assert answer_vs_saved(Trajectory(calls=[failed], final_text="3 lahmacun"), resolver, "tr") == (
        None,
        [],
    )


def test_a_saved_note_the_user_did_not_ask_for_fails(resolver):
    from evals.scoring import ToolCall, Trajectory, invented_notes

    case = {"prompt": "Hall 3'e 2 acılı Adana ve 2 ayran aç."}

    def saved(note):
        args = {"items": [{"name": "Adana Kebab", "quantity": 2, "options": ["Spicy"],
                           "note": note}, {"name": "Ayran", "quantity": 2}]}  # fmt: skip
        return invented_notes(case, Trajectory(calls=[ToolCall("create_order", args)]), resolver)

    assert saved("soğansız") == ["saved a note the user did not ask for: 'soğansız'"]
    assert saved("acılı Adana (2 adet)") == []  # only restates the line
    assert saved("") == []


def test_a_case_can_require_what_the_answer_says(resolver):
    """Calling get_inventory is not the answer: "I could not find it" used to pass."""
    case = CASES["inventory-flatbread-count"]
    call = ToolCall("get_inventory", {"search": "flatbread"})

    def result(answer):
        return score(case, Trajectory(calls=[call], final_text=answer), resolver)

    assert result("We have 212 flatbreads in stock.").passed
    lost = result("I could not find flatbread in the inventory. Which name is it under?")
    assert lost.reasons == [r"answer does not match /\d/"]


def test_a_top_n_answer_must_name_the_right_items_in_order(resolver):
    """magistral-small, "Which 3 items brought in the most revenue yesterday?": it left sort
    out, got the best sellers and presented them as the answer. And with the right five rows
    for "top 5 best-selling" it once listed the fifth one first, which used to pass."""
    best, earners = top(resolver, "quantity", 5), top(resolver, "revenue", 3)

    def top5(answer, **args):
        call = ToolCall("get_top_items", {"date_from": "yesterday", **args})
        return score(CASES["report-top5-yesterday"], Trajectory([call], answer), resolver)

    assert top5("1. " + "\n2. ".join(best), limit=5).passed
    # no limit: ten rows came back, the answer gives the first five of them
    assert top5(", ".join(name.upper() for name in best)).passed
    reordered = top5(", ".join([best[4], *best[:4]]), limit=5)
    assert reordered.reasons == [
        f"answer puts {best[4]} before {best[3]} (the top 5 by quantity: {', '.join(best)})"
    ]
    ten = top(resolver, "quantity", 10)
    assert "which is not in the top 5 by quantity" in top5(", ".join(ten)).reasons[0]

    def top3(answer, **args):
        call = ToolCall("get_top_items", {"date_from": "yesterday", **args})
        return score(CASES["report-top3-revenue-yesterday"], Trajectory([call], answer), resolver)

    assert top3(", ".join(earners), sort="revenue", limit=3).passed
    assert top3(", ".join(earners), sort="revenue").passed
    assert best[:3] != earners  # or the case would not tell the two rankings apart
    by_quantity = top3(", ".join(best[:3]), limit=3)
    assert by_quantity.reasons[0] == "get_top_items: args.sort is missing"
    assert "answer leaves out" in by_quantity.reasons[1]
    # the right call, the wrong rows in the answer
    assert not top3(", ".join(best[:3]), sort="revenue", limit=3).passed


@pytest.mark.parametrize(
    ("answer", "truth", "said"),
    [
        ("Revenue was TRY 1,648,399.25 last week.", 1648399.25, True),
        ("Revenue was 1,648,399 TRY.", 1648399.25, True),
        ("About ₺1.65 million.", 1648399.25, True),
        ("Roughly 1,648K in revenue.", 1648399.25, True),
        ("Revenue was 1,648,400.", 1648399.25, False),  # rounded to hundreds: not what it says
        ("Around 1.6 million.", 1648399.25, True),
        ("Around 1.7 million.", 1648399.25, False),
        ("We took 709 orders.", 709, True),
        ("We took 710 orders between 2026-11-30 and 2026-12-06.", 709, False),
        ("Food cost was 24.4% of revenue.", 24.4, True),
        ("Food cost was about 24%.", 24.4, True),
        ("Food cost was 25%.", 24.4, False),
        ("The average rating was 4.09 (4.1 stars).", 4.09, True),
        ("The average rating was 4.1.", 4.09, True),
        ("4 out of 5 stars across 239 reviews.", 4.09, False),  # a stray 4 is not 4.09
        ("It takes 5 minutes.", 5_000_000, False),  # 'm' of minutes is not millions
    ],
)
def test_a_number_is_said_the_way_answers_round_it(answer, truth, said):
    assert says_number(answer, truth) is said


def test_names_are_found_as_an_answer_writes_them():
    names = ["dineIn", "credit_card", "Adana Kebab", "Kebab", "hot", "grill"]
    found = named_items("Dine-in paid by credit card: 3 Adana Kebabs. The hottest GRILL.", names)
    assert set(found) == {"dineIn", "credit_card", "Adana Kebab", "grill"}  # not 'hot', not 'Kebab'
    assert found["dineIn"] < found["credit_card"] < found["Adana Kebab"] < found["grill"]


def test_an_analytics_answer_must_say_what_the_data_says(resolver):
    """A dashboard, the pivot or SQL can answer these, so the case lists facts, not calls."""
    week = resolver.query(
        {"dataset": "orders", "metrics": ["orders", "avg_ticket"], "period": "last_week"}
    )
    orders, ticket = week["totals"]["orders"], week["totals"]["avg_ticket"]
    case = CASES["analytics-orders-last-week"]

    def result(case, answer, tool="get_business_overview", is_error=False):
        calls = [ToolCall(tool, {"period": "last_week"}, is_error=is_error)]
        return score(case, Trajectory(calls, answer), resolver)

    assert result(case, f"Last week: {orders} orders, average ticket TRY {ticket:,.2f}.").passed
    assert result(case, f"{orders} orders at {ticket:,.2f} each.", tool="analyze").passed
    wrong = result(case, f"Last week: {orders + 3} orders, average ticket TRY {ticket:,.2f}.")
    assert wrong.reasons == [f"answer does not state orders = {orders:,}"]
    # the right numbers out of thin air: no call, or only failed ones
    guess = score(case, Trajectory([], f"{orders} orders, {ticket:,.2f}."), resolver)
    assert guess.reasons == ["answered without reading any data"]
    assert not result(case, f"{orders} orders, {ticket:,.2f}.", is_error=True).passed

    days = resolver.query(
        {
            "dataset": "orders",
            "metrics": ["revenue"],
            "group_by": ["weekday"],
            "sort_by": "revenue",
            "period": "last_30_days",
        }
    )["rows"]
    best, second = days[0]["weekday"], days[1]["weekday"]
    weekday = CASES["analytics-best-weekday"]
    assert result(weekday, f"{best} was the best day, ahead of {second}.").passed
    behind = result(weekday, f"{second} and {best} were the strongest days.")
    assert behind.reasons == [f"answer names {second} (right: {best})"]
    assert "answer leaves out" in result(weekday, f"{second} was the best day.").reasons[0]

    # one of two figures is enough where the case says `any`
    delivery = CASES["analytics-delivery-revenue"]
    row = next(
        r
        for r in resolver.query(delivery["facts"][0]["query"])["rows"]
        if r["channel"] == "delivery"
    )
    assert result(delivery, f"Delivery brought in {row['revenue_share_pct']}% of revenue.").passed
    assert result(delivery, f"Delivery brought in TRY {row['revenue']:,.2f}.").passed
    assert not result(delivery, "Delivery brought in a good share of revenue.").passed

    # an exact set, in any order, and nothing else from the menu
    flat = CASES["analytics-flatbread-items"]
    items = [r["item"] for r in resolver.sql(flat["facts"][0]["sql"])["rows"]]
    assert len(items) > 1
    assert result(flat, ", ".join(reversed(items)), tool="query_data").passed
    assert "answer names Lahmacun" in result(flat, ", ".join([*items, "Lahmacun"])).reasons[0]
    assert "answer leaves out" in result(flat, ", ".join(items[1:])).reasons[0]

    # what the data cannot answer must be said, not made up
    chef = CASES["analytics-unanswerable-chef"]
    assert result(chef, "Dishes are recorded per station, not per chef, so I cannot tell.").passed
    assert not result(chef, "Marcus Reed cooked the most dishes last week: 412.").passed


def test_every_analytics_case_has_an_answer_in_the_eval_world(resolver):
    """A fact that the world cannot answer (no rows, an empty value) would fail every model."""
    analytics = [c for c in SPEC["cases"] if c.get("facts")]
    assert len(analytics) >= 20
    for case in analytics:
        empty = score(case, Trajectory([ToolCall("analyze", {})], "I do not know."), resolver)
        assert not empty.passed, case["id"]


def test_a_table_name_stands_for_its_order_and_its_id(resolver):
    """pay_order(table_name="Hall 5") is the call the server wants now: scored like the
    order id it resolves to."""
    pay = Trajectory(
        calls=[ToolCall("pay_order", {"table_name": "hall 5", "method": "credit_card"})],
        final_text="The bill for Hall 5 is paid.",
    )
    assert score(CASES["approve-pay-card"], pay, resolver).passed
    wrong_table = Trajectory(
        calls=[ToolCall("pay_order", {"table_name": "Garden 2", "method": "credit_card"})],
        final_text="The bill is paid.",
    )
    assert "order_id" in score(CASES["approve-pay-card"], wrong_table, resolver).reasons[0]
    free = Trajectory(
        calls=[ToolCall("set_table_status", {"table_name": "Terrace 1", "status": "free"})],
        final_text="Terrace 1 is free.",
    )
    assert score(CASES["write-free-reserved-table"], free, resolver).passed
