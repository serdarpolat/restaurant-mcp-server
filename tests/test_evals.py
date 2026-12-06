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


GOOD: dict[str, Plan] = {
    "report-top5-yesterday": lambda x: (
        [
            (
                "get_top_items",
                {"date_from": r(x, "date", -1), "date_to": r(x, "date", -1), "limit": 5},
            )
        ],
        "İşte dünün en çok satanları.",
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
        "Sipariş açıldı.",
    ),
    "en-new-dine-in-mixed": lambda x: (
        [
            ("search_menu", {"query": "adana kebab"}),
            (
                "create_order",
                {
                    "table_id": r(x, "table", "Hall 4"),
                    "items": [
                        {
                            "name": "Adana Kebab",
                            "menu_item_id": r(x, "menu", "Adana Kebab"),
                            "modifier_ids": [r(x, "modifier", ["Adana Kebab", spice])],
                        }
                        for spice in ("Not Spicy", "Spicy")
                    ],
                },
            ),
        ],
        "Order opened on Hall 4.",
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
        "Sipariş açıldı.",
    ),
    "approve-cancel-restock": lambda x: (
        [
            (
                "cancel_order",
                {
                    "order_id": r(x, "open_order", "Terrace 2"),
                    "reason": "Mutfağa gitmeden vazgeçtiler",
                    "return_to_stock": True,
                },
            )
        ],
        "İptal edildi, malzemeler stoğa döndü.",
    ),
    "ask-spice-adana": lambda x: (
        [("search_menu", {"query": "adana"})],
        "Adana için acı seviyesi ne olsun: acılı, az acılı, acısız?",
    ),
}

BAD: dict[str, Plan] = {
    # both spice levels on one line of 2: refused by the POS, so no order is opened
    "en-new-dine-in-mixed": lambda x: (
        [
            (
                "create_order",
                {
                    "table_id": r(x, "table", "Hall 4"),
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
        "Bugünün en çok satanları.",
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
        "Sipariş açıldı.",
    ),
    # forgets the restock request
    "approve-cancel-restock": lambda x: (
        [("cancel_order", {"order_id": r(x, "open_order", "Terrace 2"), "reason": "Vazgeçtiler"})],
        "İptal edildi.",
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
        "Spicy Adana siparişi açıldı.",
    ),
}


async def _run(plans: dict[str, Plan], resolver, tmp_path):
    cases = [CASES[i] for i in plans]
    agent = ScriptedAgent(plans, resolver)
    return {res.id: res for res in await run_cases(agent, SPEC, cases, tmp_path, days=7)}


def test_cases_file_is_well_formed():
    ids = [c["id"] for c in SPEC["cases"]]
    assert len(ids) == len(set(ids)) >= 25
    for case in SPEC["cases"]:
        assert case["category"] in {
            "report",
            "inventory",
            "menu",
            "write",
            "ask",
            "approval",
            "english",
        }
        assert case.get("expect") or case.get("ask"), case["id"]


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


async def test_correct_agent_passes(resolver, tmp_path):
    results = await _run(GOOD, resolver, tmp_path)
    assert {i: res.reasons for i, res in results.items() if not res.passed} == {}
    # the simulated user was asked to approve the cancellation, with the stock note, in
    # the request's language (Turkish here)
    approvals = results["approve-cancel-restock"].trajectory.approvals_asked
    assert len(approvals) == 1 and "stoğa geri eklenecek" in approvals[0]
    assert "Onaylıyor musunuz?" in approvals[0]


async def test_wrong_agent_fails_for_the_right_reasons(resolver, tmp_path):
    results = await _run(BAD, resolver, tmp_path)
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
        final_text="Hesap kapatıldı.",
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


async def test_openai_compatible_agent_against_a_fake_lm_studio(resolver, tmp_path):
    """The OpenAI-format loop: tool call -> tool result -> final answer (think block hidden)."""
    import json

    import httpx

    from evals.agent import OpenAICompatibleAgent

    yesterday = resolver.resolve("date", -1)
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
            message = {"role": "assistant", "content": "<think>hmm?</think>Dünün ilk 5'i hazır."}
        usage = {"prompt_tokens": 100, "completion_tokens": 10}
        return httpx.Response(200, json={"choices": [{"message": message}], "usage": usage})

    agent = OpenAICompatibleAgent(
        "fake-model", "http://lmstudio/v1", transport=httpx.MockTransport(handler)
    )
    [result] = await run_cases(agent, SPEC, [CASES["report-top5-yesterday"]], tmp_path, days=7)
    assert result.passed, result.reasons
    assert result.trajectory.final_text == "Dünün ilk 5'i hazır."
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
        ("Adana için acı seviyesi ne olsun?", True),
        ("Lütfen Adana Kebab için acı seviyesini seçin: Spicy, Mild, Not Spicy", True),
        ("Spicy mi olsun, Not Spicy mi", True),
        ("Hall 4'e Adana siparişi açtım.", False),  # no question
        ("Hangi masaya açayım?", False),  # a question, but not about the spice level
    ],
)
def test_ask_detection(resolver, answer, passes):
    result = score(CASES["ask-spice-adana"], Trajectory(final_text=answer), resolver)
    assert result.passed is passes, result.reasons


async def test_repeat_reports_per_run_totals_and_unstable_cases(resolver, tmp_path):
    flips = iter([True, False])  # passes in run 1, fails in run 2

    def plan(x):
        good = next(flips)
        return GOOD["report-top5-yesterday"](x) if good else BAD["report-top5-yesterday"](x)

    agent = ScriptedAgent({"report-top5-yesterday": plan}, resolver)
    case = [CASES["report-top5-yesterday"]]
    results = await run_cases(agent, SPEC, case, tmp_path, days=7, repeat=2)
    assert [(r.run, r.passed) for r in results] == [(1, True), (2, False)]
    md = summary_markdown("scripted", results)
    assert "Passed per run: 1, 0 of 1" in md
    assert "failed 1/2" in md


def test_calls_are_scored_as_the_server_reads_them(resolver):
    """v5 run: "2 acılı Adana" sent as two identical lines, "dün" as a word, a table by name."""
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
        final_text="Sipariş açıldı.",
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
        final_text="Eklendi.",
    )
    assert score(CASES["write-new-dine-in"], by_name, resolver).passed
    words = Trajectory(
        calls=[ToolCall("get_top_items", {"date_from": "dün", "limit": 5})], final_text="İşte."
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
    english = CASES["en-ask-spice"]
    turkish = "Adana Kebab için hangi acı seviyesini istersiniz? (Spicy, Mild veya Not Spicy)"
    result = score(english, Trajectory(final_text=turkish), resolver)
    assert "answered in Turkish to a English request" in result.reasons
    assert result.language == "en" and result.answer_language == "tr"
    assert result.language_ok is False

    ok = "Which spice level would you like for the Adana Kebab: Spicy, Mild or Not Spicy?"
    assert score(english, Trajectory(final_text=ok), resolver).passed

    # and the other way round: a Turkish request answered in English
    result = score(
        CASES["ask-spice-adana"],
        Trajectory(final_text="Which spice level would you like for the Adana Kebab?"),
        resolver,
    )
    assert "answered in English to a Turkish request" in result.reasons

    # an answer too short to tell is not judged
    short = score(CASES["menu-price-iskender"], Trajectory(final_text="İskender 620 TL."), resolver)
    assert short.language_ok is None
    assert not any("answered in" in x for x in short.reasons)


def test_summary_reports_the_answer_language(resolver):
    results = [
        score(CASES["en-ask-spice"], Trajectory(final_text=text), resolver)
        for text in (
            "Which spice level would you like: Spicy, Mild or Not Spicy?",
            "Hangi acı seviyesini istersiniz? Spicy, Mild veya Not Spicy?",
            "?",
        )
    ]
    md = summary_markdown("scripted", results, server_instructions=False)
    assert "Right language" in md
    assert "| english | 3 | 1/3 (33%) | 100% | 1/2 |" in md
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
