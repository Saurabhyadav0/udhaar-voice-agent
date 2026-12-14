# Munim ji: a Hindi voice agent for a kirana shop's udhaar khata

A shopkeeper serving a queue can't stop to open a notebook or an app. Munim ji lets him keep the credit book by talking, in Hindi or Hinglish:

> "रमेश के खाते में ढाई सौ लिख दो, आटा और तेल"
> Munim ji: "रमेश कुमार जी के खाते में ₹250 उधार, आटा और तेल। लिख दूँ?"
> "हाँ"
> Munim ji: "लिख दिया। रमेश जी का कुल बाकी ₹730।"

It also answers "सुरेश का कितना बाकी है?", reads out who owes the most, undoes a wrong entry, and prepares a polite Hindi WhatsApp reminder with the customer's balance (one tap to send).

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # put your Anthropic API key in .env
uvicorn app.main:app --reload
```

Open http://localhost:8000 in **Chrome** (desktop or Android), allow the microphone, press the button and talk. There is also a text box for noisy moments.

Tests: `pytest -q`

## How it works

```
Chrome mic --(Web Speech API, hi-IN, 3 alternatives)--> text
   --> POST /api/turn --> Claude + ledger tools (app/agent.py)
   --> short Hindi reply --> Chrome speechSynthesis (hi-IN)
                      \--> SQLite ledger (app/ledger.py), logs/turns.jsonl
```

- **Speech in and out run in the browser.** No audio streaming, no telephony, no paid STT/TTS. Only the LLM call costs anything.
- **Names** (`app/names.py`): Chrome returns names in Devanagari or Roman and often slightly wrong (रमेस, "Ramesh ji", रमेश भैया). Both sides are reduced to a rough phonetic key and fuzzy matched. Close calls (Ramesh vs Rakesh) come back as *ambiguous* and the agent asks instead of guessing.
- **STT alternatives** are passed to the model, because the recogniser's second guess often has the right name or amount.
- **Confirm before write is enforced by the server, not only the prompt.** Entries are staged with `propose_entry`; `confirm_pending` is refused in the same turn as the proposal, so the model cannot write money entries before the shopkeeper has heard the read-back. `tests/test_core.py::test_two_turn_conversation_writes_once` covers a model that tries to skip it.
- **Sanity limits**: whole rupees only, > 0, ≤ ₹50,000 per entry (a bigger number in a kirana udhaar is almost always a mishearing).
- **Every turn is logged** to `logs/turns.jsonl` (what was heard, STT confidence, alternatives, tool calls, reply, latency) so failures can be found by reading real conversations.

## Files

| Path | What |
|---|---|
| `app/agent.py` | system prompt, tool definitions, conversation loop, confirm rule |
| `app/ledger.py` | SQLite ledger, balances, undo, WhatsApp reminder link |
| `app/names.py` | Devanagari/Roman name normalisation and fuzzy matching |
| `app/main.py` | FastAPI server, turn logging |
| `static/index.html` | voice UI, live ledger table |
| `tests/test_core.py` | name matching, ledger maths, confirm rule, scripted conversation |

## Note (who it is for, what broke, tester feedback, next week, tools)

_To be written after real testing._
