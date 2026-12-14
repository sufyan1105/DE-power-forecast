"""Run the 30 eval questions through the agent; write answers next to SQL-computed reference values.

    uv run python eval/run_eval.py            # all questions
    uv run python eval/run_eval.py 1 14 27    # some ids

Grade by hand afterwards: fill the `grade` column (correct / partial / wrong) and `failure_mode`.
"""
import csv
import json
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from powercast import agent, db, tools  # noqa: E402

HERE = Path(__file__).parent


def reference(item):
    if "sql" in item:
        return db.query(item["sql"]).round(3).to_dict("records")
    if "tool" in item:
        r = tools.TOOLS[item["tool"]](**item.get("args", {}))
        return {k: v for k, v in r.items() if k != "hourly"}
    return item["expected"]


def main(ids):
    items = [i for i in json.loads((HERE / "questions.json").read_text()) if not ids or i["id"] in ids]
    model = agent.MODEL.replace(":", "-").replace("/", "-")
    out = HERE / f"results_{date.today().isoformat()}_{model}.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, ["id", "type", "question", "reference", "answer", "tools_called",
                               "seconds", "grade", "failure_mode"])
        w.writeheader()
        for item in items:
            t = time.time()
            try:
                r = agent.ask(item["q"])
            except Exception as e:
                r = {"answer": f"ERROR: {e}", "trace": []}
            row = {"id": item["id"], "type": item["type"], "question": item["q"],
                   "reference": json.dumps(reference(item), default=str),
                   "answer": r["answer"],
                   "tools_called": json.dumps([{"tool": c["tool"], "args": c["args"]} for c in r["trace"]]),
                   "seconds": round(time.time() - t, 1), "grade": "", "failure_mode": ""}
            w.writerow(row)
            f.flush()
            print(f"#{item['id']} ({row['seconds']}s) {r['answer'][:150]!r}")
    print(f"\nWrote {out}. Fill in grade + failure_mode by hand.")


if __name__ == "__main__":
    main([int(a) for a in sys.argv[1:]])
