# replay.py
import json, sys
from furhat import GameState, GameResponse, update_state, guess_threshold, MAX_GUESSES

def replay(path):
    s = GameState(); n = 0; last_round = None
    for line in open(path, encoding="utf-8"):
        d = json.loads(line)
        if "round" in d and d["round"] != last_round:
            s = GameState(); last_round = d["round"]; n = 0
            print(f"--- round {d['round']} ---")
        r = GameResponse(**d["result"])
        kind = update_state(s, d["heard"], r)
        n += 1
        print(f"{n:2d} {kind:10s} conf={s.confidence:3d} thr={guess_threshold(s)}  {d['heard'][:40]!r}")
        if s.won or s.wrong_guesses >= MAX_GUESSES:
            print("--- round over ---")
            s = GameState(); n = 0

if __name__ == "__main__":
    replay(sys.argv[1])