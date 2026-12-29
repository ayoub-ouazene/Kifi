"""A representative high-volume group chat for digest tests (240 messages).

A university class group ("L3 Info G2") over two days: Darija in Arabizi and
Arabic letters, French, English loanwords. Most of it is noise (greetings,
"hhh", stickers, "+1", football, food), with six key items hidden inside:
announcements, deadlines and action items, one of them forwarded twice and
one with follow-up questions in later messages.

Deterministic (fixed seed). Used by ``test_group_digest.py`` and the merge
contract test.
"""

from __future__ import annotations

import asyncio
import json
import random
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

SENDERS = ["Amina", "Karim", "Yacine", "Sara", "Walid", "Nesrine", "Rayan", "Lina", "Délégué Anis", "Mehdi"]

# id-less key items: (key, kind, sender, text). Positions are fixed below.
KEY_ITEMS: dict[str, tuple[str, str, str]] = {
    "exam_room": ("announcement", "Délégué Anis", "📢 Important: l'examen de Réseaux t7awel l salle B12, nafs l'heure (8h30)"),
    "tp3": ("deadline", "Sara", "Le TP3 de BDD lazem yetb3ath 9bel dimanche 23h59 3la moodle, format PDF brk"),
    "trip": ("deadline", "Amina", "Inscription f la sortie scientifique avant jeudi, 1500 DA 3andi ana"),
    "attendance": ("action", "Délégué Anis", "@Karim ab3at liste des présents l prof ghodwa 9bel 10h"),
    "retake": ("announcement", "Nesrine", "الأستاذ قال الامتحان الاستدراكي يوم 15 جانفي على الساعة 9 صباحا"),
    "timetable": ("action", "Délégué Anis", "Kol wa7ed ychouf l'emploi du temps jdid w y3amer le formulaire ta3 les groupes"),
}  # fmt: skip

_NOISE = [
    "salam", "salam 3likom", "wa3alaykoum salam", "hhhhh", "hhh 😂😂", "😂😂😂", "👍", "ok", "wakha", "merci",
    "sahit khouya", "+1", "<Media omitted>", "sticker omitted", "image omitted", "This message was deleted",
    "mdr", "ptdr", "ih", "la", "bonsoir", "cc", "ouais", "😭😭", "?", "bravo", "mabrouk", "nice", "top",
    "ok merci", "yatik saha", "ana tani", "wesh", "hamdoulah", "inchallah", "سلام", "ههههه", "صحيت", "واخا",
]  # fmt: skip
_CHATTER = [
    "chkoun chaf match lbare7?", "hhh had prof ga3 ma fhamt walou", "rani f lcafé ta3 la fac", "wach rakom dirou?",
    "kayen chkoun 3andou cours ta3 l'analyse?", "chhal ja l'note ta3 l'interro?", "rani 3ayan bezzaf lyoum",
    "chkoun yji yakoul m3ana?", "l wifi ta3 la fac ga3 ma ykhdemch", "la3bin mlih lbare7 sah",
    "wach men chapitre fel interro?", "rani ndawer 3la stylo hhh", "ma3andich data", "chkoun 3andou chargeur?",
    "nta tro7 l bibliothèque?", "had l'exo s3ib bezzaf", "lazem nrouhou l cafe ghodwa hhh",
    "wach dert f l'projet ta3 java?", "kifach dert l'exo 3?", "rani nsayi n9ra chwiya",
    "واش راكم يا جماعة", "كاين واحد عندو الدرس تاع الشبكات؟", "راني تعبان بزاف", "شكون شاف الماتش البارح؟",
    "lyoum kan cours mlih", "chkoun yaaref l'heure ta3 bus?", "had chi ma fhamtou ga3", "wach rayek f la série?",
]  # fmt: skip

_TAILS = ["", "", " hhh", " 😂", " ya kho", " lol", " ?", " sah", " wallah", " bezzaf", " 3la jal", " ya jma3a"]

# After these keys, the chat follows up on them (questions, repeats).
_FOLLOW_UPS = {
    "tp3": ["wach l'heure exacte ta3 TP3?", "23h59 ya kho, kima 9al Sara", "ok merci"],
    "trip": ["chhal l'prix?", "1500 DA kima 9alet Amina", "nkhalsou 3andha?"],
    "attendance": ["ok nab3atha 9bel 10h inchallah"],
}

_POSITIONS = {"exam_room": 18, "tp3": 61, "trip": 97, "attendance": 140, "retake": 176, "timetable": 214}
_FORWARDED = {"exam_room": 122}  # forwarded again later (exact repeat)
TOTAL = 240


def build_group_chat(seed: int = 7) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Return ``(history, key_positions)``.

    *history* is a list of ``{"sender", "text", "timestamp"}`` turns, oldest
    first (the backend's ``conversation_history``). *key_positions* maps each
    key item to its 1-based position, i.e. its message id after filtering.
    """
    rng = random.Random(seed)
    start = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
    fixed: dict[int, tuple[str, str]] = {}
    for key, pos in _POSITIONS.items():
        _, sender, text = KEY_ITEMS[key]
        fixed[pos] = (sender, text)
        for offset, follow in enumerate(_FOLLOW_UPS.get(key, ()), 1):
            fixed[pos + offset * 2] = (rng.choice(SENDERS), follow)
    for key, pos in _FORWARDED.items():
        fixed[pos] = (KEY_ITEMS[key][1], KEY_ITEMS[key][2])

    history = []
    now = start
    for position in range(1, TOTAL + 1):
        # Mostly seconds-to-minutes apart, with a night break and a few quiet hours.
        if position == 120:
            now += timedelta(hours=10)
        elif position % 45 == 0:
            now += timedelta(hours=2, minutes=rng.randint(0, 40))
        else:
            now += timedelta(seconds=rng.randint(10, 240))
        if position in fixed:
            sender, text = fixed[position]
        elif rng.random() < 0.55:
            sender, text = rng.choice(SENDERS), rng.choice(_NOISE)
        else:
            # People rarely type the exact same line twice: vary the tail.
            sender, text = rng.choice(SENDERS), rng.choice(_CHATTER) + rng.choice(_TAILS)
        history.append({"sender": sender, "text": text, "timestamp": now.isoformat()})
    return history, dict(_POSITIONS)


# ---------------------------------------------------------------------------
# A fake LLM that answers map and reduce prompts like a decent model would
# ---------------------------------------------------------------------------
_LINE_RE = re.compile(r"^\[(\d+)\](?: \w{3} \d{2}:\d{2})? [^:]+: (.*)$")
_ITEM_RE = re.compile(r"^I(\d+) \| (\w+) \| due: (.*?) \| (.*)$")


def chat_lines(messages, tag="chat"):
    user = messages[-1]["content"] if messages[-1]["role"] == "user" else messages[1]["content"]
    for m in messages:
        if m["role"] == "user" and f"<{tag}>" in m["content"]:
            user = m["content"]
            break
    block = user.split(f"<{tag}>", 1)[1].split(f"</{tag}>", 1)[0] if f"<{tag}>" in user else ""
    return [(int(g[0]), g[1]) for g in (_LINE_RE.match(line).groups() for line in block.strip().splitlines() if _LINE_RE.match(line))]


def is_map(messages):
    return messages[0]["content"].startswith("# ROLE\nYou read one slice")


class FakeGroupLLM:
    """Behaves like a decent LLM: finds the fixture's key items, writes compliant bullets.

    *miss*: key names it overlooks in the map step. *bad_reduce*: how many
    reduce answers are wrong before a good one (drops the last item).
    """

    def __init__(self, miss=(), bad_reduce=0, max_bullets=4):
        self.miss = set(miss)
        self.bad_reduce = bad_reduce
        self.max_bullets = max_bullets
        self.calls = []
        self.in_flight = 0
        self.peak = 0

    async def __call__(self, messages):
        self.calls.append(messages)
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        await asyncio.sleep(0.001)
        self.in_flight -= 1
        if is_map(messages):
            return SimpleNamespace(text=self._map(messages), tokens_used=100)
        return SimpleNamespace(text=self._reduce(messages), tokens_used=50)

    def _map(self, messages):
        items = []
        for mid, text in chat_lines(messages):
            for key, (kind, _, key_text) in KEY_ITEMS.items():
                if key_text in text and key not in self.miss:
                    items.append({"kind": kind, "text": f"[{key}] {key_text[:60]}", "due": None, "source_ids": [mid]})
        return "```json\n" + json.dumps({"items": items, "topic": "football and the cafeteria"}) + "\n```"

    def _reduce(self, messages):
        lines = messages[1]["content"].split("<items>\n", 1)[1].split("\n</items>", 1)[0].splitlines()
        ids = [f"I{_ITEM_RE.match(line).group(1)}" for line in lines]
        if self.bad_reduce:
            self.bad_reduce -= 1
            ids = ids[:-1]
        groups = [ids[i :: self.max_bullets] for i in range(min(self.max_bullets, len(ids)))]
        while len(groups) < 3:
            groups.append(groups[-1][:1])
        return json.dumps({"bullets": [{"text": "Summary of " + ", ".join(g), "items": g} for g in groups]})
