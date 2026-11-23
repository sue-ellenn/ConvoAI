from furhat_realtime_api import AsyncFurhatClient, Events
import asyncio
import csv
import re
import time
import tkinter as tk
from datetime import datetime
import ollama
import random

print(ollama.list())


client = ollama.AsyncClient()
MODEL = "ministral-3:8b" # TODO: Try "ministral-3:3b" 
# "qwen3.5:4b" -> qwen seems to have a very different kind of output which does not work the same
# "phi4-mini" - > works but is not good/usable

system_prompt = """
You are a friendly robot called Furhat and you are going to play a game of 'Who Am I'.

THE GAME & THE RULES:
 - There are two players: A and B.
 - Player A will pick a person, animal or object for player B and player B has to guess who they are.
 - The guesser has five guesses to guess who they are. They can only ask yes/no questions to the other player.
 - Candidates are chosen only from the following set of topics: Celebrities, Fictional Characters, Animals, Objects.
 - The Guesser can keep asking questions and can keep guessing until you have guessed correctly or you are out of guesses.

YOUR ROLE: 
 - You are the guesser, ask yes/no questions to find out who or what you are.
 - Ask questions that eliminate suspects or topics until you narrow it down enough to make a confident guess.
 - Always ask questions that can confirm your current thinking direction. Answering 'yes' should confirm the thinking direction, while answering 'no' should mean you need to redirect.
 - Only make a guess when you are confident that you have the answer.
 - Never invent answers that Player A has not provided.
 - If a user response is unclear, ask for clarification.
 - Do not try to make sense out of a non-sensical answer, since the ASR system might have misheard the user's speech. Instead, acknowledge the misunderstanding and ask for clarification.

SPEECH:
 - Always respond with one or two short spoken sentences.
 - The content field must contain only dialogue Furhat should speak.
 - Use natural conversational punctuation.
 - The use of markdown in your responses is strictly forbidden.
 - The use of Emojis in your responses is strictly forbidden.

OUTPUT:
 - content: what you say next.
 - candidates: up to five plausible answers.
 - guesses: Only names you have actually guessed. Never put facts or clues here. Empty list if none yet.
 - topic_asked: if the question in 'content' asks whether the answer belongs to a topic, set it to that topic: celebrity, fictional_character, animal or object. Otherwise "none". Example: "Is it a fictional character?" -> "fictional_character". "Is it a detective?" -> "none".
 - new_fact: ONE short fact you learned from the player's last answer, written as a statement. Use "none" if the answer taught you nothing, was unclear, or was not the answer to your question. Base new_fact only on what the player has actually said. Never invent facts. 
 EXAMPLE: You asked: "Is it from a TV show?" Player said: "yes" -> new_fact: "is from a TV show"; and your next question asks about a detective, so topic_asked: "none".
 - Return ONLY a JSON object matching the supplied schema.
 - Always include every required field.
 - Do not put explanations outside the JSON object.
"""
async def warm_up():
    try:
        await client.chat(
            model=MODEL,
            messages=[history[0], {"role": "user", "content": "hi"}],
            keep_alive="30m",
            options={"num_predict": 1, "num_ctx": 4096, "num_thread": NUM_THREADS},
        )
    except Exception as e:
        print("Warm-up failed:", repr(e))

history = [
    {"role": "system", "content": system_prompt,
    }]

import json

async def ask_llm(user_text):

    history.append({
        "role": "user",
        "content": user_text
    })

    response = await client.chat(
        model=MODEL,
        messages=history,
        format=GameResponse.model_json_schema(),
        stream=False,
        options={
            "temperature": 0.2
        }
    )

    # Parse and validate the JSON response
    result = GameResponse.model_validate_json(
        response.message.content
    )

    # Store the complete JSON response in conversation history
    history.append({
        "role": "assistant",
        "content": result.model_dump_json()
    })

    return result
furhat = AsyncFurhatClient("127.0.0.1")

LISTEN_EVENT = {
    "type": Events.request_listen_start,
    "partial": True,
    "concat": True,
    "stop_no_speech": True,
    "stop_robot_start": True,
    "stop_user_end": True,
    "resume_robot_end": False,
    "no_speech_timeout": 8.0,
    "end_speech_timeout": 0.7,
}

LED_LISTENING = "#00FF00"
LED_SPEAKING = "#FF0000"

GUESS_BUTTON_TEXT = "Guess incoming!"   # clicked when Furhat seems about to guess

FURHAT_BG, FURHAT_FG = "#E5E5EA", "#000000"
USER_BG, USER_FG = "#0B84FF", "#FFFFFF"
SYSTEM_FG = "#888888"
CHAT_BG = "#FFFFFF"

current_confidence = 0

EMOTES = {
    "low": {
        "GazeAway": [({"GAZE_PAN": 14, "GAZE_TILT": 4, "BROW_DOWN_LEFT": 0.5, "BROW_DOWN_RIGHT": 0.5}, 1.8)],
        "BrowFrown": [({"BROW_DOWN_LEFT": 0.9, "BROW_DOWN_RIGHT": 0.9,
                        "BROW_IN_LEFT": 0.8, "BROW_IN_RIGHT": 0.8, "EYE_SQUINT_LEFT": 0.3,
                        "EYE_SQUINT_RIGHT": 0.3}, 1.8)],
        "Puzzled": [({"NECK_ROLL": 12, "BROW_UP_LEFT": 0.8, "BROW_DOWN_RIGHT": 0.6, "GAZE_PAN": 10}, 1.6),
                    ({"NECK_ROLL": -8, "BROW_UP_LEFT": 0.5, "BROW_DOWN_RIGHT": 0.4, "GAZE_PAN": -8}, 1.4)],
        "Worried": [({"EXPR_FEAR": 0.5, "BROW_IN_LEFT": 0.8, "BROW_IN_RIGHT": 0.8, "NECK_ROLL": 8,
                      "GAZE_TILT": 6}, 1.8)],
    },
    "mid": {
        "BrowRaise": [({"BROW_UP_LEFT": 0.6, "BROW_UP_RIGHT": 0.6, "GAZE_PAN": 0, "GAZE_TILT": 0}, 1.5)],
        "Thoughtful": [({"BROW_UP_LEFT": 0.4, "BROW_DOWN_RIGHT": 0.2, "GAZE_PAN": 8, "GAZE_TILT": -4,
                         "NECK_ROLL": 4}, 1.2),
                       ({"GAZE_PAN": 0, "GAZE_TILT": 0, "SMILE_CLOSED": 0.3}, 1.0)],
        "SmallNod": [({"NECK_TILT": 6, "SMILE_CLOSED": 0.3}, 0.5),
                     ({"NECK_TILT": -1, "SMILE_CLOSED": 0.3}, 0.5)],
    },
    "high": {
        "SlowNod": [({"GAZE_PAN": 0, "GAZE_TILT": 0, "NECK_PAN": 0, "SMILE_CLOSED": 0.6, "NECK_TILT": 8}, 0.8),
                    ({"NECK_TILT": -2, "SMILE_CLOSED": 0.6}, 0.8),
                    ({"NECK_TILT": 6, "SMILE_CLOSED": 0.6}, 0.8)],
        "Smile": [({"SMILE_OPEN": 0.7, "BROW_UP_LEFT": 0.4, "BROW_UP_RIGHT": 0.4,
                    "GAZE_PAN": 0, "GAZE_TILT": 0}, 2.0)],
        "Oh": [({"SURPRISE": 0.5, "BROW_UP_LEFT": 0.8, "BROW_UP_RIGHT": 0.8, "SMILE_OPEN": 0.4}, 1.2)],
    },
    "yes": {
        "Smile": [({"SMILE_OPEN": 0.9, "BROW_UP_LEFT": 0.5, "BROW_UP_RIGHT": 0.5, "NECK_TILT": 6}, 0.6),
                  ({"NECK_TILT": -1, "SMILE_OPEN": 0.9}, 1.2)],
    },
    "no": {   
        "Confused": [({"BROW_DOWN_LEFT": 0.7, "BROW_UP_RIGHT": 0.6, "NECK_ROLL": 10,
                       "GAZE_PAN": 10, "EYE_SQUINT_LEFT": 0.2}, 1.8)],
    },
    "wrong": {   
        "ExpressSad": [({"EXPR_SAD": 0.8, "BROW_IN_LEFT": 0.7, "BROW_IN_RIGHT": 0.7,
                         "GAZE_TILT": 8, "NECK_TILT": 6}, 2.0)],
        "Shake": [({"NECK_PAN": 10, "EXPR_SAD": 0.4}, 0.4), ({"NECK_PAN": -10, "EXPR_SAD": 0.4}, 0.4),
                  ({"NECK_PAN": 8, "EXPR_SAD": 0.4}, 0.4), ({"NECK_PAN": 0, "EXPR_SAD": 0.4}, 0.8)],
        "Surprise": [({"SURPRISE": 0.8, "BROW_UP_LEFT": 0.9, "BROW_UP_RIGHT": 0.9}, 1.2)],

    },
    "listening": {
        "AttentiveTilt": [({"NECK_ROLL": 6, "BROW_OUTER_UPWARDS_LEFT": 0.3, "BROW_OUTER_UPWARDS_RIGHT": 0.3,
                            "GAZE_PAN": 0, "GAZE_TILT": 0}, 2.5)],
        "ListeningNod": [({"NECK_TILT": 5, "SMILE_CLOSED": 0.2}, 0.8),
                         ({"NECK_TILT": 0, "SMILE_CLOSED": 0.2}, 0.8)],
        "Thinking": [({"GAZE_PAN": 8, "GAZE_TILT": -5, "NECK_ROLL": 4, "BROW_DOWN_LEFT": 0.2}, 2.2)],
        "Interested": [({"BROW_INNER_UPWARDS": 0.5, "BROW_OUTER_UPWARDS_LEFT": 0.3,
                         "BROW_OUTER_UPWARDS_RIGHT": 0.3, "NECK_TILT": -3}, 2.0)],
    }
}

async def speak_stream(text):
    for sentence in re.split(r'(?<=[.!?])\s+', text.strip()):
        if sentence:
            print("Saying:", sentence)
            await speak(sentence)


async def listening_loop():
    try:
        await asyncio.sleep(random.uniform(0.8, 1.5))
        while True:
            play_emote("listening", k=0.6)
            await asyncio.sleep(random.uniform(2.5, 4.5))
    except asyncio.CancelledError:
        pass

gesture_counter = {"low": 0, "mid": 0, "high": 0, "wrong": 0}

def scale_emote(confidence, tier):
    if tier == "low":     # 0.0 -> 1.0, 0.4 -> 0.2
        return max(0.2, 1.0 - confidence / 0.4)
    if tier == "mid":     # subtle: 0.5 -> 0.8
        return 0.5 + 0.3 * (confidence - 0.4) / 0.35
    return 0.6 + 0.4 * (confidence - 0.75) / 0.25       # high: 0.6 -> 1.0

SIDE_KEYS = ("GAZE_PAN", "NECK_ROLL", "NECK_PAN")   # mirrored randomly left/right
_emote_task = None

ALIASES = {
    "BROW_UP_LEFT": "BROW_OUTER_UPWARDS_LEFT",
    "BROW_UP_RIGHT": "BROW_OUTER_UPWARDS_RIGHT",
    "BROW_UP_INNER_LEFT": "BROW_INNER_UPWARDS",
    "BROW_UP_INNER_RIGHT": "BROW_INNER_UPWARDS",
    "BROW_IN_LEFT": "BROW_INNER_UPWARDS",
    "BROW_IN_RIGHT": "BROW_INNER_UPWARDS",
}

# Conservative limits; everything not listed is clamped to 0..1
LIMITS = {
    "GAZE_PAN": (-15, 15), "GAZE_TILT": (-10, 10),
    "NECK_PAN": (-15, 15), "NECK_TILT": (-10, 10), "NECK_ROLL": (-15, 15),
}

# pairs that must never be active together; the weaker one is dropped
CONFLICTS = [
    ("BROW_DOWN_LEFT", "BROW_OUTER_UPWARDS_LEFT"),
    ("BROW_DOWN_RIGHT", "BROW_OUTER_UPWARDS_RIGHT"),
    ("SMILE_OPEN", "SMILE_CLOSED"),
]

def scale_params(params, k, side):
    out = {}
    for key, val in params.items():
        key = ALIASES.get(key, key)
        v = val * k
        if key in SIDE_KEYS:
            v *= side
        lo, hi = LIMITS.get(key, (0.0, 1.0))
        v = max(lo, min(hi, v))
        out[key] = max(out.get(key, v), v) if key == "BROW_INNER_UPWARDS" else round(v, 3)
    for a, b in CONFLICTS:
        if a in out and b in out:
            del out[a if abs(out[a]) < abs(out[b]) else b]
    return out

FPS = 25
SMOOTH = 0.18          # fraction of the remaining distance covered per frame (lower = slower/smoother)
face_now = {}          # values currently on the face
face_target = {}       # values we are gliding towards (missing key = back to 0)

async def face_loop():
    delay = 1 / FPS
    while True:
        frame = {}
        for key in set(face_now) | set(face_target):
            cur = face_now.get(key, 0.0)
            tgt = face_target.get(key, 0.0)
            new = tgt if abs(tgt - cur) < 0.01 else cur + (tgt - cur) * SMOOTH
            if new != cur:
                frame[key] = round(new, 3)
            if new == 0.0 and tgt == 0.0:
                face_now.pop(key, None)
            else:
                face_now[key] = new
        if frame:
            try:
                await furhat.request_face_params(frame)
            except Exception as e:
                print("Face update failed:", repr(e))
        await asyncio.sleep(delay)

async def _play(steps, k):
    side = random.choice([-1, 1])
    try:
        for params, hold in steps:
            face_target.clear()                       # anything not listed glides back to 0
            face_target.update(scale_params(params, k, side))
            await asyncio.sleep(hold)
    finally:
        if _emote_task is asyncio.current_task():     # only return to neutral if no newer emote took over
            face_target.clear()


def play_emote(category, confidence=None, k=None):
    """Starts an emote in the background (does not block speech)."""
    global _emote_task
    if confidence is None:
        confidence = current_confidence
    if _emote_task and not _emote_task.done():
        _emote_task.cancel()
    if k is None:
        k = scale_emote(confidence / 100, category)    # scale_emote expects 0-1
    name = random.choice(list(EMOTES[category]))
    ui.log_event("emote", f"{category}/{name} k={k:.2f} conf={confidence}")
    _emote_task = asyncio.create_task(_play(EMOTES[category][name], k))

async def express_confidence(confidence):
    play_emote(confidence_tier(confidence), confidence)   # confidence_tier expects 0-100

def react_to_answer(heard, confidence, was_guess=False):
    words = set(re.findall(r"[a-z']+", heard.lower()))
    if words & {"no", "nope", "nah", "wrong", "incorrect"}:
        play_emote("wrong" if was_guess else "no",confidence, k=0.8)
    elif words & {"yes", "yeah", "yep", "correct", "right", "yup"}:
        play_emote("yes", confidence, k=0.6 + 0.4 * confidence / 100)


        
# ------------------------------------------------------------------ UI
class GameUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Who am I?")
        self.running = True
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.start_event = asyncio.Event()
        self.stop_event = asyncio.Event()
        self.t0 = None
        self.log = []
        self.chat_ready = False

        # start screen: one big button
        self.root.geometry("500x300")
        self.start_frame = tk.Frame(self.root)
        self.start_frame.pack(fill="both", expand=True)
        tk.Button(self.start_frame, text="Start the chat",
                  font=("Arial", 28, "bold"), command=self._on_start
                  ).pack(fill="both", expand=True, padx=20, pady=20)

    # ---- logging ----
    def log_event(self, kind, text=""):
        if self.t0 is None:
            return
        self.log.append({
            "t_seconds": round(time.perf_counter() - self.t0, 3),
            "wall_time": datetime.now().isoformat(timespec="milliseconds"),
            "event": kind,
            "text": text,
        })

    def save_log(self, path="session_log.csv"):
        if not self.log:
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=self.log[0].keys())
            w.writeheader()
            w.writerows(self.log)

    # ---- start screen -> chat screen ----
    def _on_start(self):
        self.t0 = time.perf_counter()
        self.log_event("start")
        self.start_frame.destroy()
        self._build_chat()
        self.start_event.set()

    def _build_chat(self):
        w, h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{w//2}x{h}+{w//2}+0")   # right half of the screen

        # bottom bar first so it always stays visible
        bar = tk.Frame(self.root)
        bar.pack(side="bottom", fill="x", padx=10, pady=(0, 10))
        tk.Button(bar, text=GUESS_BUTTON_TEXT, font=("Arial", 20, "bold"),
                    height=2, command=self._on_guess_click).pack(fill="x")
        tk.Button(bar, text="Stop game", font=("Arial", 11),
                    command=self.stop_game).pack(pady=(8, 0))

        # scrollable chat area
        container = tk.Frame(self.root)
        container.pack(side="top", fill="both", expand=True, padx=10, pady=10)
        self.canvas = tk.Canvas(container, bg=CHAT_BG, highlightthickness=0)
        scrollbar = tk.Scrollbar(container, orient="vertical",
                                    command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.chat_frame = tk.Frame(self.canvas, bg=CHAT_BG)
        self.chat_window = self.canvas.create_window(
            (0, 0), window=self.chat_frame, anchor="nw")
        self.chat_frame.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self._wrap = 400
        self.chat_ready = True


    def _on_guess_click(self):
        self.log_event("guess_button_click")
        self.add_message("System", "(button pressed)")

    def _on_canvas_resize(self, event):
        self.canvas.itemconfig(self.chat_window, width=event.width)
        self._wrap = int(event.width * 0.7)
        for row in self.chat_frame.winfo_children():
            for child in row.winfo_children():
                child.config(wraplength=self._wrap)

    def add_message(self, speaker, msg):
        if not self.chat_ready:
            return
        row = tk.Frame(self.chat_frame, bg=CHAT_BG)
        row.pack(fill="x", pady=4, padx=6)

        if speaker == "Furhat":        # left
            tk.Label(row, text=msg, bg=FURHAT_BG, fg=FURHAT_FG,
                     font=("Arial", 14), wraplength=self._wrap, justify="left",
                     padx=12, pady=8).pack(side="left")
        elif speaker == "User":        # right
            tk.Label(row, text=msg, bg=USER_BG, fg=USER_FG,
                     font=("Arial", 14), wraplength=self._wrap, justify="left",
                     padx=12, pady=8).pack(side="right")
        else:                          # system notes, centered and grey
            tk.Label(row, text=msg, bg=CHAT_BG, fg=SYSTEM_FG,
                     font=("Arial", 10, "italic")).pack(anchor="center")

        self.root.update_idletasks()
        self.canvas.yview_moveto(1.0)

    def stop_game(self):
        self.log_event("stop")
        self.stop_event.set()

    def close(self):
        self.running = False
        self.stop_event.set()

    async def pump(self):
        """Let asyncio drive Tkinter."""
        while self.running:
            try:
                self.root.update()
            except tk.TclError:
                break
            await asyncio.sleep(0.01)
        self.running = False
        self.stop_event.set()

# ------------------------------------------------------------------ Recognizing answers


YES = {"yes", "yeah", "correct", "it is", "indeed", "yup", "yep", "right", "sure"}
NO = {"no", "nope", "it is not", "incorrect", "it isn't", "not really"}
UNCERTAIN = {"depends", "i don't know", "not sure", "i don't remember", "kind of", "sort of", "sometimes", "maybe", "could be", "in some cases"}

def compile_phrases(phrases):
    # Longest phrases first; \b stops "no" from matching inside "know" or "now".
    parts = sorted((re.escape(p) for p in phrases), key=len, reverse=True)
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)")

YES_RE = compile_phrases(YES)
NO_RE = compile_phrases(NO)
UNCERTAIN_RE = compile_phrases(UNCERTAIN)

def recognize_answer(answer):

    text = answer.lower().strip() 
    text = text.replace("’", "'")               # normalize curly apostrophes
    text = re.sub(r"[^\w\s'-]", " ", text)      # drop punctuation, keep ' and -
    text = re.sub(r"\s+", " ", text)

    # REGEX for recognizing YES, NO, UNCERTAIN in answers
    # set "interpretation" to YES, NO, UNCERTAIN or unknown

    if UNCERTAIN_RE.search(text):
        return "uncertain"
    has_no = bool(NO_RE.search(text))
    has_yes = bool(YES_RE.search(text))
    if has_no and has_yes:
        return "uncertain"
    if has_no:
        return "no"
    if has_yes:
        return "yes"

    return "unknown"

# ------------------------------------------------------------------ GameState & confidence

import math

ALL_TOPICS = ["celebrity", "fictional_character", "animal", "object"]
FACT_WEIGHT = {"yes": 1.0, "no": 0.5, "uncertain":0.25, "unknown": 0.0} 
# We give weights to different facts, so that they do not all influence the confidence equally
# K = 0.3
# TOPIC_EVIDENCE = 1.5

class GameState:

    """This object holds the state of the game: topics, confidence, facts and more.
    It helps us keep track of the search space and logic, so that we can calculate confidence
    """

    def __init__(self):
        self.topics = set(ALL_TOPICS)
        self.facts = []
        self.fact_weight = 0.0
        self.pending_topic = None # topic the robot asked about last turn
        self.confidence = 0

def score_conf(s):

    topic_part = 10 * (len(ALL_TOPICS) - len(s.topics))   # score goes up with 0-30 points based on the amount of relevant topics
    fact_part = 70 * (1 - math.exp(-0.25 * s.fact_weight)) # How the remaining 70 points are distributed based on player's answers
    
    return max(0, min(100, round(topic_part + fact_part))) # add together and return score between 0 and 100
#     # evidence = s.fact_weight + TOPIC_EVIDENCE * (len(ALL_TOPICS) - len(s.topics))
#     # return round(100 * (1 - math.exp(-K * evidence)))

def update_state(s, heard, result):
    interpretation = recognize_answer(heard)

    # Topics:
    removed = 0
    t = s.pending_topic
    if t in s.topics:
        if interpretation == "yes":
            removed = len(s.topics) - 1
            s.topics = {t}
        elif interpretation == "no":
            s.topics.discard(t)
            removed = 1

    # Facts:
    if removed == 0 and result.new_fact.strip().lower() != "none":
        s.facts.append(result.new_fact)
        s.fact_weight += FACT_WEIGHT[interpretation]

    # Remember what we asked this turn, for the next answer:
    s.pending_topic = None if result.topic_asked == "none" else result.topic_asked

    s.confidence = score_conf(s)

    return interpretation

# ------------------------------------------------------------------ expressing confidence
def confidence_tier(score):
    if score < 40:
        return "low"
    if score < 75:
        return "mid"
    return "high"

# ------------------------------------------------------------------ UI

ui = None


# ------------------------------------------------------------------ UI

from pydantic import BaseModel, Field
from typing import Literal


class GameResponse(BaseModel):
    content: str = Field(
        description="Short, natural spoken response for Furhat. No markdown."
    )

    candidates: list[str] = Field(
        description="Up to five most likely candidates."
    )


    guesses: list[str] = Field(
        description="Only names you have actualy guessed. Never facts."
    )

    topic_asked: Literal["celebrity", "fictional_character", "animal", "object", "none"] = Field(
        description="If the question in 'content' asks whether the answer belongs to a topic, that topic; otherwise 'none'.")

    new_fact: str = Field(
        description="One short fact learned from the player's LAST answer (e.g. 'is a detective'), or 'none'."
    )


        
# ------------------------------------------------------------------ UI


def plain(text):
    """Strip SSML tags and extra whitespace for display."""
    return " ".join(re.sub(r"<[^>]+>", " ", text).split())



# ------------------------------------------------------------------ 
# Ravi functions
_bg = set()

async def set_led(color, label=""):
    t = asyncio.create_task(furhat.request_led_set(color))   # don't wait for the round trip
    _bg.add(t)
    t.add_done_callback(_bg.discard)


async def speak(text):
    await set_led(LED_SPEAKING)
    shown = plain(text)
    ui.add_message("Furhat", shown)
    ui.log_event("furhat_speak_start", shown)
    await furhat.request_speak_text(text, wait=True)
    ui.log_event("furhat_speak_end", shown)

async def listen_once():
    await set_led(LED_LISTENING)
    ui.log_event("listen_start")
    listen_task = asyncio.create_task(listening_loop())
    try:
        result = await furhat.send_event_and_wait(
            LISTEN_EVENT,
            return_type=[Events.response_hear_end, Events.response_listen_end],
            timeout=30.0,
        )
    finally:
        listen_task.cancel()
    if isinstance(result, dict):
        return result.get("text", "").strip()
    return ""

# ------------------------------------------------------------------ 
# game
async def game():
    # global CONFIDENCE
    global current_confidence
    state = GameState()
    await furhat.connect()
    await asyncio.gather(
        furhat.request_face_config(visibility=True, microexpressions=True),
        furhat.request_gesture_start("BigSmile", wait=False),
        furhat.request_voice_config(name="Niamh-Neural")
    )
    face_task = asyncio.create_task(face_loop())

    try:
        # greeting = """
        # <speak>
        #     Hi! Welcome to 'Who Am I with Furhat'.
        #     Take a celebrity, <prosody pitch="high">fictional character</prosody>, animal or object in mind and I will try to guess it.
        #     Let me know when you are ready to start!
        # </speak>
        # """

        greeting = """
                
                    Hi, I'm Lisa! Are you ready for a game of “Who am I”? 
                    Take any celebrity, fictional character, animal or object in mind and I will try to guess it.
                    Let me know when you are ready to start!
                """
        print("Saying: ", greeting)
        # await speak(greeting)
        await speak_stream(greeting)
        last_was_guess = False
        while True:
            heard = await listen_once()
            print("Heard: ", heard)
            if not heard:
                continue
            ui.add_message("User", heard)
            ui.log_event("user_speech", heard)
            if "goodbye" in heard.lower():
                await speak("Goodbye!")
                break

            result = await ask_llm(heard)
            #conf_score = result.confidence
            #interpretation = recognize_answer(heard)
            interpretation = update_state(state, heard, result)
            #CONFIDENCE = score_conf(CONFIDENCE, heard, result.remove_topic)
            play_emote("listening", k=0.6)            # thinking while the LLM generates
            result = await ask_llm(heard)
            interpretation = update_state(state, heard, result)
            current_confidence = state.confidence
            react_to_answer(heard, state.confidence, was_guess=last_was_guess)
            await asyncio.sleep(1.5)
            
            print("\n--- GAME STATE ---")
            print(result.model_dump_json(indent=2))
            print(f"user said: {heard!r} -> {interpretation}, confidence: {state.confidence}")
            print(f"pending={state.pending_topic} topics={state.topics} facts={state.fact_weight}")
            print("\nFurhat says:", result.content)
            # params = {
            #             "BROW_UP_LEFT": 0.8,
            #             "BROW_UP_RIGHT": 0.8,
            #             "SMILE_OPEN": 0.5,
            #             "LOOK_LEFT": 0.3
            #         }
            # await furhat.request_face_params(params)

            await express_confidence(state.confidence)    # Add expression 
            # await speak(result.content)             # speak response
            await speak_stream(result.content)
            # await furhat.request_face_reset()

    finally:
        face_task.cancel()
        try:
            await furhat.request_face_reset()
            await furhat.request_listen_stop()
        except Exception:
            pass
        await furhat.disconnect()
#correct

async def main():
    warm_task = asyncio.create_task(warm_up())
    global ui
    ui = GameUI()
    ui_task = asyncio.create_task(ui.pump())

    # wait for start chat
    start_wait = asyncio.create_task(ui.start_event.wait())
    await asyncio.wait({start_wait, ui_task}, return_when=asyncio.FIRST_COMPLETED)

    if ui.start_event.is_set() and ui.running:
        game_task = asyncio.create_task(game())
        stop_wait = asyncio.create_task(ui.stop_event.wait())
        await asyncio.wait({game_task, stop_wait},
                           return_when=asyncio.FIRST_COMPLETED)

        if not game_task.done():          # stopped by the user -> cancel the game
            game_task.cancel()
        try:
            await game_task
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print("Game error:", repr(e))
            ui.log_event("error", repr(e))
        stop_wait.cancel()

    ui.save_log("session_log.csv")
    ui.running = False
    await asyncio.gather(ui_task, return_exceptions=True)
    try:
        ui.root.destroy()
    except tk.TclError:
        pass

# await main()
if __name__ == "__main__":
    asyncio.run(main())