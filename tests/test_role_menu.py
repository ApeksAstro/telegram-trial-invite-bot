"""Start menu (ROLE_MENU): student / parent / teacher / just looking."""

import pytest

from bot.config import Config
from bot.service import Service
from bot.store import Store
from tests.test_service import (
    ADMIN,
    BOB,
    BOT_ID,
    EVA,
    Clock,
    FakeApi,
    group_msg,
    join_request,
    private,
)

MOM = {"id": 7, "first_name": "Мама", "username": "mom"}
KID = {"id": 8, "first_name": "Коля"}
CHANNEL = "@apeks_astro"


def pick(user, code):
    return {
        "callback_query": {
            "id": "q",
            "from": user,
            "data": f"role:{code}",
            "message": {"message_id": 3, "chat": {"id": user["id"]}},
        }
    }


@pytest.fixture
def menu():
    api, clock = FakeApi(), Clock()
    cfg = Config(
        token=f"{BOT_ID}:secret",
        admin_ids=frozenset({ADMIN}),
        db_path=":memory:",
        auto_approve=True,
        role_menu=True,
        required_channel_id=CHANNEL,
    )
    service = Service(api, Store(":memory:"), cfg, clock)
    service.bot_username = "trial_bot"
    service.handle(group_msg("/bind", ADMIN))
    for user in (EVA, BOB, MOM, KID):
        api.channel_members[user["id"]] = "member"
    api.calls.clear()
    return service, api, clock


def buttons(api, chat_id):
    params = next(
        p for m, p in reversed(api.calls) if m == "sendMessage" and p["chat_id"] == chat_id
    )
    return [b["callback_data"] for row in params["reply_markup"]["inline_keyboard"] for b in row]


def test_menu_comes_after_the_channel_check(menu):
    service, api, _ = menu
    api.channel_members[EVA["id"]] = "left"
    service.handle(private("/start", EVA))
    assert "подпишитесь на наш канал" in api.sent(EVA["id"])[-1]
    assert service.store.get_visitor(EVA["id"]) is None

    api.channel_members[EVA["id"]] = "member"
    service.handle(
        {"callback_query": {"id": "q", "from": EVA, "data": "check_sub:", "message": {}}}
    )
    assert buttons(api, EVA["id"]) == ["role:s", "role:p", "role:t", "role:o"]
    assert service.store.get(EVA["id"]) is None  # no trial until a role is picked


def test_student_gets_the_one_time_links(menu):
    service, api, _ = menu
    service.handle(private("/start", EVA))
    service.handle(pick(EVA, "s"))
    row = service.store.get(EVA["id"])
    assert row["status"] == "approved"
    assert row["invite_link"] in api.sent(EVA["id"])[-1]
    assert service.store.get_visitor(EVA["id"])["role"] == "student"
    assert api.last("editMessageText")["text"] == "Ваш выбор: 🎓 Я ученик"

    sent_before = len(api.calls)
    service.handle(join_request(EVA))
    assert service.store.get(EVA["id"])["status"] == "active"
    # No parent, so the only message goes to the student.
    assert [p["chat_id"] for m, p in api.calls[sent_before:] if m == "sendMessage"] == [EVA["id"]]
    # Pressing an old menu again does not open a second trial.
    service.handle(pick(EVA, "p"))
    assert "Доступ в чат открыт" in api.sent(EVA["id"])[-1]
    assert service.store.get_visitor(EVA["id"])["ref_code"] is None


def test_parent_gets_a_link_for_the_child_and_admins_see_who_came(menu):
    service, api, _ = menu
    service.handle(private("/start sponsor_x", MOM))
    service.handle(pick(MOM, "p"))
    assert service.store.get(MOM["id"]) is None  # a parent gets no trial
    code = service.store.get_visitor(MOM["id"])["ref_code"]
    assert code.startswith("fam_")
    instruction, card = api.sent(MOM["id"])[-2:]
    assert "Перешлите ребёнку" in instruction
    assert f"https://t.me/trial_bot?start={code}" in card
    assert "@trial_bot" in card
    assert "Родитель:" in api.sent(ADMIN)[-1]

    # The parent opening their own link changes nothing.
    service.handle(private(f"/start {code}", MOM))
    assert service.store.get_visitor(MOM["id"])["referred_by"] is None

    # The child opens the forwarded link and picks «student».
    service.handle(private(f"/start {code}", KID))
    kid = service.store.get_visitor(KID["id"])
    assert kid["referred_by"] == MOM["id"]
    assert kid["source"] == "sponsor_x"  # the parent's sponsor carries over
    service.handle(pick(KID, "s"))
    trial = service.store.get(KID["id"])
    assert trial["referred_by"] == MOM["id"] and trial["status"] == "approved"
    assert "от родителя: Мама (@mom)" in api.sent(ADMIN)[-1]
    sent_to_mom = len(api.sent(MOM["id"]))
    service.handle(join_request(KID))
    assert len(api.sent(MOM["id"])) == sent_to_mom + 1
    assert "По вашей ссылке" in api.sent(MOM["id"])[-1] and "Коля" in api.sent(MOM["id"])[-1]

    # Someone else opens the same link and does not pick a role yet.
    service.handle(private(f"/start {code}", BOB))

    api.calls.clear()
    service.handle(private("/parents", ADMIN))
    summary = api.sent(ADMIN)[-1]
    assert "перешли: 2, вошли в чат: 1" in summary
    service.handle(
        {"callback_query": {"id": "q", "from": {"id": ADMIN}, "data": f"par:{MOM['id']}"}}
    )
    detail = api.sent(ADMIN)[-1]
    assert "Коля" in detail and "ученик; в чате, вошёл" in detail
    assert "Боб" in detail and "ещё не выбрал роль" in detail
    assert "Перешли: 2" in detail


def test_parent_link_is_stable_and_child_skips_sponsor_limit(menu):
    service, api, _ = menu
    service.store.add_source("full", "Полная", ADMIN, 0, max_uses=1)
    service.handle(private("/start full", EVA))
    service.handle(pick(EVA, "s"))  # uses up the only place of the sponsor link
    service.handle(private("/start full", MOM))
    assert "Лимит переходов" in api.sent(MOM["id"])[-1]

    service.handle(private("/start", MOM))
    service.handle(pick(MOM, "p"))
    code = service.store.get_visitor(MOM["id"])["ref_code"]
    service.handle(private("/start", MOM))
    service.handle(pick(MOM, "p"))
    assert service.store.get_visitor(MOM["id"])["ref_code"] == code


def test_teacher_and_curious_get_no_link(menu):
    service, api, _ = menu
    service.handle(private("/start", EVA))
    api.calls.clear()
    service.handle(pick(EVA, "t"))
    text = api.sent(EVA["id"])[-1]
    assert "Рады видеть вас в наших рядах" in text
    assert "из первых рядов" in text and "https://t.me/apeks_astro" in text
    assert "createChatInviteLink" not in api.methods()
    assert service.store.get(EVA["id"]) is None
    assert "Педагог:" in api.sent(ADMIN)[-1]

    service.handle(private("/start", BOB))
    api.calls.clear()
    service.handle(pick(BOB, "o"))
    assert "Рады видеть вас" in api.sent(BOB["id"])[-1]
    assert api.sent(ADMIN) == []  # «just looking» does not ping admins
    assert service.store.role_counts() == {"teacher": 1, "other": 1}


def test_admin_views_include_roles(menu):
    service, api, _ = menu
    service.handle(private("/start", MOM))
    service.handle(pick(MOM, "p"))
    service.handle(private("/start", EVA))
    service.handle(pick(EVA, "s"))

    api.calls.clear()
    service.handle(private("/panel", ADMIN))
    panel = api.sent(ADMIN)[-1]
    assert "Выбрали в меню: ученик 1 · родитель 1 · педагог 0 · интересуется 0" in panel
    assert "par:" in buttons(api, ADMIN)

    service.handle(private("/export", ADMIN))
    doc = api.last("sendDocument")["files"]["document"][1].decode("utf-8")
    assert "роль=student" in doc
    assert "Без пробного доступа" in doc and "роль=parent" in doc

    service._show_user_card(ADMIN, "@mom")
    card = api.sent(ADMIN)[-1]
    assert "В меню выбрал: родитель" in card and "По его ссылке пришли: 0" in card


def test_without_role_menu_start_works_as_before():
    api, clock = FakeApi(), Clock()
    cfg = Config(
        token=f"{BOT_ID}:secret", admin_ids=frozenset({ADMIN}), db_path=":memory:",
        auto_approve=True,
    )  # fmt: skip
    service = Service(api, Store(":memory:"), cfg, clock)
    service.handle(group_msg("/bind", ADMIN))
    service.handle(private("/start", EVA))
    assert service.store.get(EVA["id"])["status"] == "approved"
    assert service.store.get_visitor(EVA["id"]) is None
