"""The conversation: Claude with ledger tools, plus a confirm-before-write rule
that the server enforces (not just the prompt).

Money entries go through propose_entry -> (shopkeeper says yes) -> confirm_pending.
confirm_pending is refused in the same turn as the proposal, so the model cannot
propose and confirm by itself before the shopkeeper has heard the read-back.
"""
import json
import os
import time
from dataclasses import dataclass, field

import anthropic
from dotenv import load_dotenv

load_dotenv()

from .ledger import Ledger, LedgerError

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5")

SYSTEM = """You are "Munim ji", a voice assistant that keeps the udhaar (credit) book for a small kirana shop in North India.
You talk to the shopkeeper while he is serving customers, so:
- Reply in short spoken Hindi (Devanagari script), Hinglish words are fine. One or two short sentences. No lists, no markdown, no emojis.
- Say amounts as digits with ₹, e.g. ₹250. Hindi amounts: "ढाई सौ" = 250, "साढ़े तीन सौ" = 350, "डेढ़ हज़ार" = 1500, "सवा सौ" = 125, "पौने दो सौ" = 175.
- "लिख दो / उधार / खाते में डाल दो / ले गया" means credit (customer owes more). "दे गया / जमा / चुका दिया / पैसे दिए" means payment.

Rules:
1. Before any entry, call find_customer with the name you heard. If it is ambiguous, ask which one (read the candidates). If not found, ask whether to add a new customer.
2. Never write an entry directly. Call propose_entry, then read it back ("रमेश जी के खाते में ₹250 उधार, आटा और तेल। लिख दूँ?") and wait.
3. Only after the shopkeeper clearly says yes (हाँ / ठीक है / लिख दो / yes) in a NEW message, call confirm_pending. If he corrects anything, call propose_entry again with the corrected values. If he says no, call cancel_pending.
4. If you are not sure of the amount you heard, ask again instead of guessing.
5. For balances, history, dues and reminders, use the tools and say the result briefly.
6. "गलत हो गया / undo / पिछला हटा दो" -> undo_last, then say what was removed.
"""

TOOLS = [
    {"name": "find_customer", "description": "Resolve a spoken customer name against the ledger. Always call before writing.",
     "input_schema": {"type": "object", "properties": {"spoken_name": {"type": "string"}}, "required": ["spoken_name"]}},
    {"name": "add_customer", "description": "Add a new customer (only after the shopkeeper agrees). Phone is optional, 10 digits.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}, "phone": {"type": "string"}}, "required": ["name"]}},
    {"name": "set_phone", "description": "Save or change a customer's phone number.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}, "phone": {"type": "string"}}, "required": ["name", "phone"]}},
    {"name": "propose_entry", "description": "Stage an udhaar entry for read-back. Does NOT write. name must be the exact ledger name from find_customer.",
     "input_schema": {"type": "object", "properties": {
         "name": {"type": "string"},
         "kind": {"type": "string", "enum": ["credit", "payment"]},
         "amount": {"type": "integer", "description": "whole rupees"},
         "items": {"type": "string", "description": "what was bought, if said"}},
         "required": ["name", "kind", "amount"]}},
    {"name": "confirm_pending", "description": "Write the staged entry, only after the shopkeeper said yes in a new message.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "cancel_pending", "description": "Drop the staged entry.", "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_balance", "description": "Current balance owed by a customer (exact ledger name).",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "get_history", "description": "Last few entries for a customer.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "list_dues", "description": "All customers with their balances, highest first.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "make_reminder", "description": "Prepare a polite Hindi WhatsApp payment reminder for a customer.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "undo_last", "description": "Undo the most recent entry.", "input_schema": {"type": "object", "properties": {}}},
]


@dataclass
class Session:
    messages: list = field(default_factory=list)
    pending: dict | None = None
    pending_turn: int = -1
    turn: int = 0
    reminders: list = field(default_factory=list)


class Agent:
    def __init__(self, ledger: Ledger, client: anthropic.Anthropic | None = None, model: str = MODEL):
        self.ledger = ledger
        self.client = client or anthropic.Anthropic()
        self.model = model
        self.sessions: dict[str, Session] = {}

    def run_tool(self, s: Session, name: str, args: dict) -> dict:
        L = self.ledger
        try:
            if name == "find_customer":
                return L.find(args["spoken_name"])
            if name == "add_customer":
                return L.add_customer(args["name"], args.get("phone"))
            if name == "set_phone":
                return L.set_phone(args["name"], args["phone"])
            if name == "propose_entry":
                L._cid(args["name"])  # must be an exact ledger name
                s.pending = {k: args.get(k) for k in ("name", "kind", "amount", "items")}
                s.pending_turn = s.turn
                return {"staged": s.pending, "note": "Read this back and wait for yes."}
            if name == "confirm_pending":
                if not s.pending:
                    return {"error": "nothing staged"}
                if s.pending_turn == s.turn:
                    return {"error": "the shopkeeper has not answered the read-back yet; wait for his reply"}
                p, s.pending = s.pending, None
                return {"written": L.add_entry(p["name"], p["kind"], int(p["amount"]), p.get("items"))}
            if name == "cancel_pending":
                s.pending = None
                return {"cancelled": True}
            if name == "get_balance":
                return {"name": args["name"], "balance": L.balance(args["name"])}
            if name == "get_history":
                return {"name": args["name"], "entries": L.history(args["name"])}
            if name == "list_dues":
                return {"dues": [d for d in L.dues() if d["balance"] != 0][:10]}
            if name == "make_reminder":
                r = L.reminder(args["name"])
                s.reminders.append(r)
                return r
            if name == "undo_last":
                return L.undo_last()
            return {"error": f"unknown tool {name}"}
        except (LedgerError, KeyError, ValueError) as e:
            return {"error": str(e)}

    def turn(self, session_id: str, text: str) -> dict:
        s = self.sessions.setdefault(session_id, Session())
        s.turn += 1
        s.reminders = []
        s.messages.append({"role": "user", "content": text})
        t0 = time.time()
        calls = []
        for _ in range(6):
            resp = self.client.messages.create(
                model=self.model, max_tokens=400, system=SYSTEM, tools=TOOLS, messages=s.messages)
            s.messages.append({"role": "assistant", "content": [
                {"type": "text", "text": b.text} if b.type == "text"
                else {"type": "tool_use", "id": b.id, "name": b.name, "input": b.input}
                for b in resp.content if b.type in ("text", "tool_use")]})
            uses = [b for b in resp.content if b.type == "tool_use"]
            if not uses:
                break
            results = []
            for u in uses:
                out = self.run_tool(s, u.name, u.input)
                calls.append({"tool": u.name, "input": u.input, "output": out})
                results.append({"type": "tool_result", "tool_use_id": u.id,
                                "content": json.dumps(out, ensure_ascii=False)})
            s.messages.append({"role": "user", "content": results})
        reply = " ".join(b.text for b in resp.content if b.type == "text").strip()
        # keep context bounded: drop oldest full exchanges, never split a tool pair
        while len(s.messages) > 40:
            s.messages.pop(0)
            while s.messages and not (s.messages[0]["role"] == "user" and isinstance(s.messages[0]["content"], str)):
                s.messages.pop(0)
        return {"reply": reply, "tool_calls": calls, "pending": s.pending,
                "reminders": s.reminders, "llm_ms": int((time.time() - t0) * 1000)}
