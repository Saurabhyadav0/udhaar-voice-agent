"""FastAPI server: serves the browser voice UI and one endpoint per turn.

Speech-to-text and text-to-speech run in the browser (Web Speech API, hi-IN),
so there is no audio streaming to the server and nothing to pay for besides the
LLM call. Every turn is appended to logs/turns.jsonl for failure analysis.
"""
import json
import os
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .agent import Agent
from .ledger import Ledger

ROOT = Path(__file__).resolve().parent.parent
ledger = Ledger(os.environ.get("LEDGER_DB", ROOT / "data" / "ledger.db"))
agent = Agent(ledger)
LOG = ROOT / "logs" / "turns.jsonl"
LOG.parent.mkdir(exist_ok=True)

app = FastAPI(title="Munim ji: udhaar voice agent")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


class Turn(BaseModel):
    session_id: str
    text: str
    stt_confidence: float | None = None
    stt_alternatives: list[str] = []


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.post("/api/turn")
def turn(t: Turn):
    text = t.text.strip()
    if t.stt_alternatives:
        # give the model the recogniser's other guesses; names and amounts are
        # where STT is most often wrong, and the alternatives often have them right
        text += "\n[STT alternatives: " + " | ".join(t.stt_alternatives[:3]) + "]"
    out = agent.turn(t.session_id, text)
    with LOG.open("a") as f:
        f.write(json.dumps({"ts": time.time(), "session": t.session_id, "heard": t.text,
                            "confidence": t.stt_confidence, "alternatives": t.stt_alternatives,
                            **out}, ensure_ascii=False) + "\n")
    return out


@app.get("/api/ledger")
def get_ledger():
    return {"dues": ledger.dues()}
