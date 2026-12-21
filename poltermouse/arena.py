"""Benchmark test window ("Arena").

Shows a header "Click: <WORD>" and a grid of word buttons at shuffled positions.
Each correct click starts a new round with a new word and new positions, so the
agent must look again every step. Runs as its own process and reports progress
as JSON lines on stdout (ready / round / hit / miss / done).

    python -m poltermouse.arena --rounds 5 --seed 7
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
import tkinter as tk

WORDS = ["Mango", "Kiwi", "Lemon", "Peach", "Grape", "Cherry", "Plum", "Melon",
         "Apple", "Lime", "Pear", "Fig", "Guava", "Olive", "Date", "Berry"]


def emit(**ev):
    ev["t"] = time.time()
    print(json.dumps(ev), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--buttons", type=int, default=12)
    ap.add_argument("--geometry", default="1100x750+300+250")
    args = ap.parse_args()
    rng = random.Random(args.seed)

    root = tk.Tk()
    root.title("Poltermouse Arena")
    root.geometry(args.geometry)
    root.attributes("-topmost", True)
    root.configure(bg="#f4f4f0")

    header = tk.Label(root, text="", font=("DejaVu Sans", 28, "bold"), bg="#f4f4f0", fg="#222")
    header.place(relx=0.5, y=40, anchor="center")
    status = tk.Label(root, text="", font=("DejaVu Sans", 13), bg="#f4f4f0", fg="#666")
    status.place(relx=0.5, y=82, anchor="center")
    field_ = tk.Frame(root, bg="#e8e8e2")
    field_.place(x=20, y=110, relwidth=1, width=-40, relheight=1, height=-130)

    state = {"round": 0, "target": None, "misses": 0, "buttons": []}

    def new_round():
        for b in state["buttons"]:
            b.destroy()
        state["buttons"].clear()
        state["round"] += 1
        if state["round"] > args.rounds:
            header.config(text="ALL DONE", fg="#1a7f37")
            status.config(text=f"misses: {state['misses']}")
            emit(event="done", misses=state["misses"])
            return
        words = rng.sample(WORDS, args.buttons)
        target = rng.choice(words)
        state["target"] = target
        header.config(text=f"Click: {target}", fg="#222")
        status.config(text=f"round {state['round']} of {args.rounds}")
        root.update_idletasks()
        fw, fh = field_.winfo_width(), field_.winfo_height()
        cols, rows = 4, 3
        cells = [(c, r) for c in range(cols) for r in range(rows)]
        rng.shuffle(cells)
        target_btn = None
        for word, (c, r) in zip(words, cells):
            cw, ch = fw / cols, fh / rows
            x = c * cw + rng.uniform(10, cw - 150)
            y = r * ch + rng.uniform(10, ch - 60)
            b = tk.Button(field_, text=word, font=("DejaVu Sans", 16), width=8,
                          command=lambda w=word: clicked(w))
            b.place(x=x, y=y)
            state["buttons"].append(b)
            if word == target:
                target_btn = b
        root.update_idletasks()
        cx = target_btn.winfo_rootx() + target_btn.winfo_width() // 2
        cy = target_btn.winfo_rooty() + target_btn.winfo_height() // 2
        emit(event="round", round=state["round"], target=target, cx=cx, cy=cy)

    def clicked(word):
        if word == state["target"]:
            emit(event="hit", round=state["round"], word=word)
            new_round()
        else:
            state["misses"] += 1
            emit(event="miss", round=state["round"], word=word, target=state["target"])
            status.config(text=f"wrong ({word}) - round {state['round']} of {args.rounds}")

    def ready():
        root.update_idletasks()
        emit(event="ready", x=root.winfo_rootx(), y=root.winfo_rooty(),
             w=root.winfo_width(), h=root.winfo_height())
        new_round()

    root.after(300, ready)
    root.protocol("WM_DELETE_WINDOW", lambda: (emit(event="closed"), root.destroy()))
    root.mainloop()


if __name__ == "__main__":
    sys.exit(main())
