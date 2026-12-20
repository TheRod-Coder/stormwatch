"""Keep last month's model when the new one tests clearly worse (used by the monthly retraining).

Run: python -m stormwatch.retrain_guard old_predictor.json new_predictor.json"""
import json
import subprocess
import sys

MARGIN = 0.03          # Brier skill; the test year moves each month, so small drops are noise


def worse(old, new):
    """Questions where the new model's skill fell by more than MARGIN."""
    return [h for h in ("next12", "tomorrow")
            if h in old and (h not in new or new[h]["predictor"]["brier_skill"] < old[h]["predictor"]["brier_skill"] - MARGIN)]


def main(old_path, new_path):
    old, new = json.load(open(old_path)), json.load(open(new_path))
    bad = worse(old, new)
    for h in ("next12", "tomorrow", "dog"):
        if h in new:
            print(f"::notice title={h}::skill {new[h]['predictor']['brier_skill']:.2f} "
                  f"(was {old.get(h, {}).get('predictor', {}).get('brier_skill', float('nan')):.2f}), "
                  f"learner {new[h].get('learner')}")
    if bad:
        print(f"::warning title=Kept last month's model::new model tested worse for {', '.join(bad)}")
        subprocess.run(["git", "checkout", "--", "stormwatch/predictor_model.json", "results/predictor.md",
                        "results/predictor.json"], check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
