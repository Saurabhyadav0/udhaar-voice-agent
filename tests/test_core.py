from types import SimpleNamespace

import pytest

from app.agent import Agent, Session
from app.ledger import Ledger, LedgerError
from app.names import name_key, similarity


@pytest.fixture
def L(tmp_path):
    led = Ledger(tmp_path / "t.db")
    led.add_customer("Ramesh Kumar", "9876543210")
    led.add_customer("Suresh")
    led.add_customer("Pooja Sharma")
    return led


@pytest.mark.parametrize("spoken", ["रमेश", "Ramesh ji", "रमेश भैया", "ramesh", "रमेस"])
def test_spoken_variants_find_ramesh(L, spoken):
    r = L.find(spoken)
    assert r["status"] == "found" and r["name"] == "Ramesh Kumar", r


def test_devanagari_and_roman_share_key():
    assert name_key("पूजा") == name_key("Pooja")
    assert name_key("सुरेश जी") == name_key("Suresh")


def test_close_names_are_ambiguous_not_guessed(L):
    L.add_customer("Rakesh")
    r = L.find("रमेश")
    # Ramesh Kumar still wins on first name; Rakesh vs Ramesh alone must not be silently merged
    assert r["status"] in ("found", "ambiguous")
    assert similarity("rakesh", "ramesh") < 0.85


def test_unknown_name(L):
    assert L.find("Mahendra")["status"] == "not_found"


def test_balance_credit_payment_undo(L):
    L.add_entry("Ramesh Kumar", "credit", 250, "aata, tel")
    L.add_entry("Ramesh Kumar", "payment", 100)
    assert L.balance("Ramesh Kumar") == 150
    L.undo_last()
    assert L.balance("Ramesh Kumar") == 250


@pytest.mark.parametrize("amt", [0, -5, 60000])
def test_bad_amounts_rejected(L, amt):
    with pytest.raises(LedgerError):
        L.add_entry("Suresh", "credit", amt)


def test_reminder_link(L):
    L.add_entry("Ramesh Kumar", "credit", 300)
    r = L.reminder("Ramesh Kumar")
    assert r["whatsapp_link"].startswith("https://wa.me/919876543210?text=")
    assert "₹300" in r["message"]


def test_confirm_refused_in_same_turn(L):
    a = Agent(L, client=SimpleNamespace())
    s = Session(turn=1)
    a.run_tool(s, "propose_entry", {"name": "Suresh", "kind": "credit", "amount": 200})
    out = a.run_tool(s, "confirm_pending", {})
    assert "error" in out and L.balance("Suresh") == 0
    s.turn = 2  # shopkeeper replied "haan"
    out = a.run_tool(s, "confirm_pending", {})
    assert out["written"]["balance"] == 200


def test_propose_needs_exact_ledger_name(L):
    a = Agent(L, client=SimpleNamespace())
    out = a.run_tool(Session(turn=1), "propose_entry", {"name": "रमेश", "kind": "credit", "amount": 50})
    assert "error" in out


class FakeClient:
    """Plays back a scripted model: find -> propose (turn 1), confirm (turn 2)."""
    def __init__(self, script):
        self.script = list(script)
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        blocks = self.script.pop(0)
        return SimpleNamespace(content=[SimpleNamespace(**b) for b in blocks])


def test_two_turn_conversation_writes_once(L):
    T = lambda i, n, inp: {"type": "tool_use", "id": i, "name": n, "input": inp}
    X = lambda t: {"type": "text", "text": t}
    fake = FakeClient([
        [T("a", "find_customer", {"spoken_name": "रमेश"})],
        [T("b", "propose_entry", {"name": "Ramesh Kumar", "kind": "credit", "amount": 250, "items": "आटा"}),
         T("c", "confirm_pending", {})],          # model tries to skip the read-back
        [X("रमेश जी के खाते में ₹250 उधार, आटा। लिख दूँ?")],
        [T("d", "confirm_pending", {})],
        [X("लिख दिया। रमेश जी का बाकी ₹250।")],
    ])
    a = Agent(L, client=fake)
    r1 = a.turn("s", "रमेश के खाते में ढाई सौ लिख दो, आटा")
    assert L.balance("Ramesh Kumar") == 0 and r1["pending"]["amount"] == 250
    assert any("error" in c["output"] for c in r1["tool_calls"] if c["tool"] == "confirm_pending")
    r2 = a.turn("s", "हाँ")
    assert L.balance("Ramesh Kumar") == 250 and r2["pending"] is None
