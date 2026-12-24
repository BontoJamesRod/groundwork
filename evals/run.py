"""Score the enquiry reader: rules alone, the model alone, and the two together.

    python evals/run.py evals/dev.txt
    python evals/run.py evals/test.txt --save

Uses LLM_BASE_URL and LLM_MODEL, by default a local Ollama. Answers are cached in
evals/cache/, so re-scoring is instant and anyone can check the numbers without a model.
"""

import argparse
import hashlib
import json
import os
import statistics
import time
from pathlib import Path

from groundwork.pii import redact
from groundwork.triage import SCHEMA, SYSTEM, Model, check_reply, parse, read_with_rules, triage

HERE = Path(__file__).parent


def load(path):
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            brand, intent, urgency, text = (x.strip() for x in line.split("|", 3))
            rows.append({"brand": None if brand == "-" else brand, "intent": intent,
                         "urgency": urgency, "text": text})
    return rows


class Cached:
    """Remembers answers per model, prompt and schema, so changing any of them asks again."""

    def __init__(self, model):
        self.model, self.name = model, model.name
        tag = hashlib.sha256((SYSTEM + json.dumps(SCHEMA)).encode()).hexdigest()[:8]
        self.path = HERE / "cache" / f"{model.name.replace(':', '-').replace('/', '-')}-{tag}.json"
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def __call__(self, message):
        if message not in self.data:
            t = time.time()
            text = self.model(message)
            self.data[message] = {"text": text, "seconds": round(time.time() - t, 1)}
            self.path.parent.mkdir(exist_ok=True)
            self.path.write_text(json.dumps(self.data, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
        return self.data[message]["text"]


def score(rows, read):
    """read(text) -> (brand or None when a person should decide, intent, urgency)"""
    got = [read(r["text"]) for r in rows]
    known = [(r, g) for r, g in zip(rows, got, strict=True) if r["brand"]]
    complaints = [g for r, g in zip(rows, got, strict=True) if r["intent"] == "complaint"]
    genuine = [g for r, g in zip(rows, got, strict=True) if r["intent"] != "spam"]
    urgent = [g for r, g in zip(rows, got, strict=True) if r["urgency"] == "high"]
    calm = [g for r, g in zip(rows, got, strict=True) if r["urgency"] != "high"]
    sent = [(r, g) for r, g in known if g[0] and g[1] != "spam"]
    return {
        "customers": len(known),
        "right_business": sum(g[0] == r["brand"] for r, g in sent),
        "wrong_business": sum(g[0] != r["brand"] for r, g in sent),
        "to_a_person": len(known) - len(sent),
        "intent_right": sum(g[1] == r["intent"] for r, g in zip(rows, got, strict=True)),
        "messages": len(rows),
        "complaints": len(complaints), "complaints_caught": sum(g[1] == "complaint" for g in complaints),
        "genuine": len(genuine), "genuine_binned_as_spam": sum(g[1] == "spam" and not g[3] for g in genuine),
        "urgent": len(urgent), "urgent_caught": sum(g[2] == "high" for g in urgent),
        "calm": len(calm), "calm_marked_urgent": sum(g[2] == "high" for g in calm),
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("file")
    p.add_argument("--save", action="store_true")
    p.add_argument("--errors", action="store_true", help="list the misses (never use on the test file "
                   "and then edit the rules)")
    a = p.parse_args()
    rows = load(a.file)
    model = Cached(Model(os.environ.get("LLM_BASE_URL", "http://127.0.0.1:11434/v1"),
                         os.environ.get("LLM_MODEL", "qwen2.5-coder:3b"), os.environ.get("LLM_API_KEY", ""),
                         timeout=300))

    def rules(text):
        t = read_with_rules(text)
        return t.brand, t.intent, t.urgency, False

    def alone(text):
        try:
            d = parse(model(redact(text)[0]))
        except ValueError:
            return None, "new_enquiry", "normal", True
        # The model is not asked about urgency.
        return None if d["brand"] == "none" else d["brand"], d["intent"], None, False

    bad_drafts = []

    def together(text):
        t = triage(text, model=model)
        problems = check_reply(parse(model(redact(text)[0]))["reply"], redact(text)[0])
        if problems:
            bad_drafts.append(problems)
        if a.errors:
            brand = (t.brand or "-") + ("?" if t.needs_person else "")
            print(f"{brand:<9}{t.intent:<18}{t.urgency:<7}{text[:90]}")
        return None if t.needs_person else t.brand, t.intent, t.urgency, t.needs_person

    ways = {"Rules alone": rules, "Model alone": alone, "Together": together}
    out = {"file": Path(a.file).name, "model": model.name,
           "ways": [{"name": n, **score(rows, f)} for n, f in ways.items()]}
    out["drafts_replaced"] = len(bad_drafts)
    out["median_seconds"] = statistics.median(model.data[redact(r["text"])[0]]["seconds"] for r in rows)
    for w in out["ways"]:
        print(f"{w['name']:<12} business right {w['right_business']}/{w['customers']}, "
              f"wrong {w['wrong_business']}, asked a person {w['to_a_person']} | "
              f"intent {w['intent_right']}/{w['messages']} | "
              f"complaints {w['complaints_caught']}/{w['complaints']} | "
              f"urgent {w['urgent_caught']}/{w['urgent']}, "
              f"false {w['calm_marked_urgent']}/{w['calm']} | "
              f"genuine binned {w['genuine_binned_as_spam']}")
    print(f"drafts replaced {out['drafts_replaced']}/{len(rows)}, median {out['median_seconds']}s each")
    if a.save:
        report = HERE.parent / "reports" / "triage.json"
        report.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
