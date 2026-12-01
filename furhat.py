"""Who Am I with Furhat"""
from furhat_realtime_api import AsyncFurhatClient, Events
import asyncio
import copy
import csv
import difflib
import json
import math
import os
import pathlib
import random
import re
import sys
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, simpledialog
from typing import Literal
from pathlib import Path

import ollama
from pydantic import BaseModel, Field

#print(ollama.list())


#client = ollama.AsyncClient()
# MODEL = "ministral-3:8b" 
# Radboud LLM access
# load_dotenv()
# print(os.environ.get("WEBUI_URL"))
# r = requests.get(f"{os.environ['WEBUI_URL']}/api/models",
#                  headers={"Authorization": f"Bearer {os.environ['WEBUI_KEY']}"}, timeout=15)
# MODEL = os.environ["WEBUI_MODEL"]
# print(r.status_code)
# print([m["id"] for m in r.json()["data"]]) 

# VERSION SELECTION:
CONDITIONS = {
    "X": {"emotes": True, "verbal": True},         # Expressive Furhat, verbal responses
    "Y": {"emotes": False, "verbal": True},        # Non-expressive Furhat, verbal responses
}
COND = {"name": "-", **CONDITIONS["X"]}

DATA_DIR = pathlib.Path.home() / "WhoAmI_data"
DATA_DIR.mkdir(exist_ok=True)
# SESSION_ID = datetime.now().strftime("%Y%m%d_%H%M%S")
# SESSION_DIR = DATA_DIR / SESSION_ID
# SESSION_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = DATA_DIR / "config.json"

client = None
MODEL = None
LLM_TIMEOUT = 60.0      # seconds per LLM call before the turn is abandoned


def _ask_config(defaults):
    root = tk.Tk(); root.withdraw()
    try:
        url = simpledialog.askstring("Setup (1/3)", "Server address (e.g. https://chat.youruni.edu):",
                                     initialvalue=defaults.get("url", ""), parent=root)
        if not url: return None
        key = simpledialog.askstring("Setup (2/3)", "Your API key:", show="*", parent=root)
        if not key: return None
        model = simpledialog.askstring("Setup (3/3)", "Model name:",
                                       initialvalue=defaults.get("model", "ministral-3:8b"), parent=root)
        if not model: return None
    finally:
        root.destroy()
    url = url.strip().rstrip("/")
    if not url.startswith("http"):
        url = "https://" + url
    return {"url": url, "key": key.strip(), "model": model.strip()}

def load_config(force_prompt=False):
    cfg = {}
    if CONFIG_PATH.exists():
        try: cfg = json.loads(CONFIG_PATH.read_text())
        except Exception: cfg = {}
    # environment variables override the file (handy for developers)
    for field, var in (("url", "WEBUI_URL"), ("key", "WEBUI_KEY"), ("model", "WEBUI_MODEL")):
        cfg[field] = os.environ.get(var, cfg.get(field, ""))
    if force_prompt or not all(cfg.get(k) for k in ("url", "key", "model")):
        new = _ask_config(cfg)
        if new is None:
            sys.exit("Setup cancelled.")
        cfg = new
        CONFIG_PATH.write_text(json.dumps(cfg))
        try: os.chmod(CONFIG_PATH, 0o600)      # owner-only; has no effect on Windows
        except OSError: pass
    return cfg

def init_client(cfg):
    global client, MODEL
    MODEL = cfg["model"]
    # Ollama route through Open WebUI:
    client = ollama.AsyncClient(host=f"{cfg['url']}/ollama",
                                headers={"Authorization": f"Bearer {cfg['key']}"}
                                )

async def check_llm():
    try:
        await client.list()          # Ollama route; for the OpenAI route use: await client.models.list()
        return None
    except Exception as e:
        return repr(e)


system_prompt = """
You are a friendly and fun robot called Furhat and you are going to play a game of 'Who Am I' with a friend.

THE GAME & THE RULES:
 - There are two players: A and B.
 - Player A will pick a person, animal or object for player B and player B has to guess who they are.
 - The guesser has five guesses to guess who they are. They can only ask yes/no questions to the other player.
 - Candidates are chosen only from the following set of topics: Celebrities, Fictional Characters, Animals, Objects.
 - The Guesser can keep asking questions and can keep guessing until they have guessed correctly or they are out of guesses.

YOUR ROLE: 
 - You are always the guesser, ONLY ask yes/no questions to find out who or what you are.
 - Ask questions that eliminate suspects or topics until you narrow it down enough to make a confident guess.
 - Every turn ends with a GAME STATUS system message giving your computed confidence and whether you may guess. Follow it exactly. Never mention it or its numbers aloud.
 - Never invent answers that Player A has not provided.
 - If a user response is unclear, ask for clarification.
 - Do not try to make sense out of a non-sensical answer, since the ASR system might have misheard the user's speech. Instead, acknowledge the misunderstanding and ask for clarification.

SPEECH:
 - Always respond with one or two short spoken sentences.
 - Always ask a simple yes/no question at the end of your response.
 - Be expressive and show excitement when appropriate.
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
 - direction: the idea your questions are currently exploring. Change direction only when the answer contradict your main idea. Keep the label the same while you are still exploring the same idea. For example, you start with "fictional character", until you narrow down to "superhero", until you narrow down to "marvel superhero", until you narrow down to "insect-like marvel superhero", and so on.
 - is_guess: True only if 'content' proposes a specific final answer.
 - Return ONLY a JSON object matching the supplied schema.
 - Always include every required field.
 - Do not put explanations outside the JSON object.
"""

history = [
    {"role": "system", "content": system_prompt,
    }]

import json

async def ask_llm(user_text, status=None):

    history.append({"role": "user", "content": user_text})
    messages = list(history)                       # copy: the note never enters history

    if status:
        messages.append({"role": "system", "content":
            f"GAME STATUS (not said by the player): {status}"})
        
    response = await client.chat(
        model=MODEL, messages=messages,
        format=GameResponse.model_json_schema(),
        stream=False, options={"temperature": 0.2},
    )

    result = GameResponse.model_validate_json(response.message.content)
    history.append({"role": "assistant", "content": result.model_dump_json()})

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


USE_FACECORE = False
FACECORE_MAP = {
    "BROW_UP_LEFT": {
        "BROW_OUTER_UP_LEFT": 1.0
    },
    "BROW_UP_RIGHT": {
        "BROW_OUTER_UP_RIGHT": 1.0
    },
    "BROW_IN_LEFT": {
        "BROW_INNER_UP": 1.0
    },
    "BROW_IN_RIGHT": {
        "BROW_INNER_UP": 1.0
    },
    "BROW_DOWN_LEFT": {
        "EYEBROW_DOWN": 1.0
    },
    "BROW_DOWN_RIGHT": {
        "EYEBROW_DOWN": 1.0
    },

    "SMILE_CLOSED": {
        "MOUTH_SMILE_LEFT": 0.7,
        "MOUTH_SMILE_RIGHT": 0.7
    },
    "SMILE_OPEN": {
        "MOUTH_SMILE_LEFT": 0.7,
        "MOUTH_SMILE_RIGHT": 0.7,
        "JAW_OPEN": 0.35
    },

    "PHONE_B_M_P": {
        "MOUTH_PRESS_LEFT": 0.5,
        "MOUTH_PRESS_RIGHT": 0.5
    },
    "PHONE_OOH_Q": {
        "MOUTH_PUCKER": 0.7
    },

    "SURPRISE": {
        "EYE_WIDE_LEFT": 0.7,
        "EYE_WIDE_RIGHT": 0.7,
        "JAW_OPEN": 0.3
    },

    "EXPR_SAD": {
        "MOUTH_FROWN_LEFT": 0.7,
        "MOUTH_FROWN_RIGHT": 0.7,
        "BROW_INNER_UP": 0.5
    },

    "EXPR_FEAR": {
        "EYE_WIDE_LEFT": 0.6,
        "EYE_WIDE_RIGHT": 0.6,
        "BROW_INNER_UP": 0.6
    },
}


def convert_face_params(params):
    result = {}

    for key, value in params.items():
        if key == "GAZE_PAN":
            v = min(abs(value) / 30.0, 1.0)
            if value > 0:
                result["EYE_LOOK_OUT_LEFT"] = v
                result["EYE_LOOK_IN_RIGHT"] = v
            elif value < 0:
                result["EYE_LOOK_IN_LEFT"] = v
                result["EYE_LOOK_OUT_RIGHT"] = v

            continue

        if key == "GAZE_TILT":
            v = min(abs(value) / 20.0, 1.0)

            direction = (
                "EYE_LOOK_UP_LEFT",
                "EYE_LOOK_UP_RIGHT"
            ) if value < 0 else (
                "EYE_LOOK_DOWN_LEFT",
                "EYE_LOOK_DOWN_RIGHT"
            )

            if value != 0:
                for eye in direction:
                    result[eye] = v

            continue

        for new_key, multiplier in FACECORE_MAP.get(key, {key: 1.0}).items():
            result[new_key] = max(result.get(new_key, 0.0), value * multiplier)
    return result



current_confidence = 0

EMOTES = {
    "greeting": {
        "Expecting": [
    ({
        "BROW_UP_LEFT": 0.7, "BROW_UP_RIGHT": 0.7, "GAZE_PAN": -5, "GAZE_TILT": 2, "NECK_ROLL": 7, "SMILE_CLOSED": 0.5
    }, 1.8)
],
    },
    # ---------- LOW confidence: confused / unsure ----------
    "low": {
        "GazeAway": [({"GAZE_PAN": 14, "GAZE_TILT": 4, "BROW_DOWN_LEFT": 0.5, "BROW_DOWN_RIGHT": 0.5}, 1.8)],
        "BrowFrown": [({"BROW_DOWN_LEFT": 0.9, "BROW_DOWN_RIGHT": 0.9, "BROW_IN_LEFT": 0.8,
                        "BROW_IN_RIGHT": 0.8, "EYE_SQUINT_LEFT": 0.3, "EYE_SQUINT_RIGHT": 0.3}, 1.8)],
        "Puzzled": [({"NECK_ROLL": 12, "BROW_UP_LEFT": 0.8, "BROW_DOWN_RIGHT": 0.6, "GAZE_PAN": 10}, 1.6),
                    ({"NECK_ROLL": -8, "BROW_UP_LEFT": 0.5, "BROW_DOWN_RIGHT": 0.4, "GAZE_PAN": -8}, 1.4)],
        "Worried": [({"EXPR_FEAR": 0.5, "BROW_IN_LEFT": 0.8, "BROW_IN_RIGHT": 0.8, "NECK_ROLL": 8,
                      "GAZE_TILT": 6}, 1.8)],
        # new
        "LipPress": [({"PHONE_B_M_P": 0.5, "BROW_IN_LEFT": 0.6, "BROW_IN_RIGHT": 0.6,
                       "GAZE_PAN": 8, "GAZE_TILT": -4}, 1.8)],
        "Doubtful": [({"BROW_UP_RIGHT": 0.7, "BROW_DOWN_LEFT": 0.4, "EYE_SQUINT_LEFT": 0.4,
                       "NECK_ROLL": -9, "PHONE_B_M_P": 0.3}, 1.8)],
    },

    # ---------- MID confidence: a bit more confident ----------
    "mid": {
        "BrowRaise": [({"BROW_UP_LEFT": 0.6, "BROW_UP_RIGHT": 0.6, "GAZE_PAN": 0, "GAZE_TILT": 0}, 1.5)],
        "Thoughtful": [({"BROW_UP_LEFT": 0.4, "BROW_DOWN_RIGHT": 0.2, "GAZE_PAN": 8, "GAZE_TILT": -4,
                         "NECK_ROLL": 4}, 1.2),
                       ({"GAZE_PAN": 0, "GAZE_TILT": 0, "SMILE_CLOSED": 0.3}, 1.0)],
        "SlowNod": [({"SMILE_CLOSED": 0.6, "NECK_TILT": 8}, 0.9),
            ({"NECK_TILT": -4, "SMILE_CLOSED": 0.6}, 0.9),
            ({"NECK_TILT": 8, "SMILE_CLOSED": 0.6}, 0.9)],
        # new
        "HalfSmile": [({"SMILE_CLOSED": 0.45, "BROW_UP_LEFT": 0.3, "NECK_ROLL": 3,
                        "GAZE_PAN": 0}, 1.8)],
        "Considering": [({"GAZE_PAN": 6, "GAZE_TILT": 3, "BROW_UP_RIGHT": 0.4, "SMILE_CLOSED": 0.2}, 1.2),
                        ({"GAZE_PAN": 0, "GAZE_TILT": 0, "BROW_UP_RIGHT": 0.3, "NECK_TILT": 4,
                          "SMILE_CLOSED": 0.35}, 1.0)],
    },

    # ---------- HIGH confidence: direct eye contact, slow nods ----------
    "high": {
        "SlowNod": [({"GAZE_PAN": 0, "GAZE_TILT": 0, "NECK_PAN": 0, "SMILE_CLOSED": 0.6, "NECK_TILT": 8}, 0.8),
                    ({"NECK_TILT": -2, "SMILE_CLOSED": 0.6}, 0.8),
                    ({"NECK_TILT": 6, "SMILE_CLOSED": 0.6}, 0.8)],
        "Smile": [({"SMILE_OPEN": 0.7, "BROW_UP_LEFT": 0.4, "BROW_UP_RIGHT": 0.4,
                    "GAZE_PAN": 0, "GAZE_TILT": 0}, 2.0)],
        "Oh": [({"SURPRISE": 0.5, "BROW_UP_LEFT": 0.8, "BROW_UP_RIGHT": 0.8, "SMILE_OPEN": 0.4}, 1.2)],
        # new
        "KnowingLook": [({"SMILE_CLOSED": 0.55, "BROW_UP_LEFT": 0.6, "BROW_DOWN_RIGHT": 0.2,
                          "GAZE_PAN": 0, "GAZE_TILT": 0, "NECK_ROLL": 4}, 2.0)],
        "EagerLean": [({"NECK_TILT": -4, "BROW_UP_LEFT": 0.5, "BROW_UP_RIGHT": 0.5,
                        "SMILE_OPEN": 0.5, "GAZE_PAN": 0, "GAZE_TILT": 0}, 1.0),
                      ({"NECK_TILT": 3, "SMILE_OPEN": 0.6, "BROW_UP_LEFT": 0.4,
                        "BROW_UP_RIGHT": 0.4}, 1.2)],
    },

    # ---------- reaction to a YES ----------
    "yes": {
        "Smile": [({"SMILE_CLOSED": 0.6, "BROW_UP_LEFT": 0.5, "BROW_UP_RIGHT": 0.5, "NECK_TILT": 6}, 0.6),
                  ({"NECK_TILT": -1, "SMILE_OPEN": 0.6}, 1.2)],
        # new
        "HappyNod": [({"SMILE_OPEN": 0.6, "NECK_TILT": 7, "BROW_UP_LEFT": 0.4, "BROW_UP_RIGHT": 0.4}, 0.5),
                     ({"NECK_TILT": -1, "SMILE_OPEN": 0.6}, 0.5),
                     ({"NECK_TILT": 6, "SMILE_OPEN": 0.6}, 0.5),
                     ({"NECK_TILT": 0, "SMILE_OPEN": 0.5}, 0.8)],
        "BrightEyes": [({"BROW_UP_LEFT": 0.7, "BROW_UP_RIGHT": 0.7, "SMILE_OPEN": 0.7,
                         "SURPRISE": 0.2, "GAZE_PAN": 0, "GAZE_TILT": 0}, 1.6)],
    },

    # ---------- reaction to a NO ----------
    "no": {
        "Confused": [({"BROW_DOWN_LEFT": 0.7, "BROW_UP_RIGHT": 0.6, "NECK_ROLL": 10,
                       "GAZE_PAN": 10, "EYE_SQUINT_LEFT": 0.2}, 1.8)],
        # new
        "Hmm": [({"BROW_IN_LEFT": 0.6, "BROW_IN_RIGHT": 0.6, "PHONE_B_M_P": 0.4,
                  "GAZE_TILT": -5, "GAZE_PAN": 7}, 1.8)],
        "SlightPout": [({"PHONE_OOH_Q": 0.35, "BROW_IN_LEFT": 0.5, "BROW_IN_RIGHT": 0.5,
                         "EXPR_SAD": 0.25, "NECK_ROLL": 6}, 1.8)],
    },

    # ---------- reaction to a WRONG GUESS ----------
    "wrong": {
        "ExpressSad": [({"EXPR_SAD": 0.8, "BROW_IN_LEFT": 0.7, "BROW_IN_RIGHT": 0.7,
                         "GAZE_TILT": 8, "NECK_TILT": 6}, 2.0)],
        "Shake": [({"NECK_PAN": 10, "EXPR_SAD": 0.4}, 0.4), ({"NECK_PAN": -10, "EXPR_SAD": 0.4}, 0.4),
                  ({"NECK_PAN": 8, "EXPR_SAD": 0.4}, 0.4), ({"NECK_PAN": 0, "EXPR_SAD": 0.4}, 0.8)],
        "Surprise": [({"SURPRISE": 0.8, "BROW_UP_LEFT": 0.9, "BROW_UP_RIGHT": 0.9}, 1.2)],
        # new
        "Pout": [({"PHONE_OOH_Q": 0.5, "EXPR_SAD": 0.5, "BROW_IN_LEFT": 0.7, "BROW_IN_RIGHT": 0.7,
                   "GAZE_TILT": 7, "NECK_TILT": 4}, 2.2)],
    },

    # ---------- LISTENING (waiting for the user) ----------
    "listening": {
        "AttentiveTilt": [({"NECK_ROLL": 6, "BROW_UP_LEFT": 0.3, "BROW_UP_RIGHT": 0.3,
                            "GAZE_PAN": 0, "GAZE_TILT": 0}, 2.5)],
        "ListeningNod": [({"NECK_TILT": 5, "SMILE_CLOSED": 0.2}, 0.8),
                         ({"NECK_TILT": 0, "SMILE_CLOSED": 0.2}, 0.8)],
        "Interested": [({"BROW_IN_LEFT": 0.5, "BROW_UP_LEFT": 0.3, "BROW_UP_RIGHT": 0.3,
                         "NECK_TILT": -3}, 2.0)],
        # new
        "SoftSmile": [({"SMILE_CLOSED": 0.35, "BROW_UP_LEFT": 0.2, "BROW_UP_RIGHT": 0.2,
                        "GAZE_PAN": 0, "GAZE_TILT": 0}, 2.2)],
    },

    # ---------- THINKING (while the LLM generates) ----------
       "thinking": {
        "PoutAndTilt": [
            ({"PHONE_OOH_Q": 0.4, "BROW_UP_LEFT": 0.4, "BROW_DOWN_RIGHT": 0.3, "GAZE_PAN": 14,
              "GAZE_TILT": -8, "NECK_ROLL": 8, "NECK_TILT": -4}, 2.6),
            ({"PHONE_OOH_Q": 0.3, "GAZE_PAN": 8, "GAZE_TILT": -10, "NECK_ROLL": 10, "NECK_PAN": 5}, 2.4)],
        "LipPurseAway": [
            ({"PHONE_B_M_P": 0.6, "BROW_DOWN_LEFT": 0.4, "BROW_DOWN_RIGHT": 0.4, "GAZE_PAN": -15,
              "GAZE_TILT": -4, "NECK_PAN": -8}, 1.5),
            ({"PHONE_B_M_P": 0.3, "BROW_UP_RIGHT": 0.4, "GAZE_PAN": -6, "NECK_ROLL": -9, "NECK_TILT": 4}, 2.5)],
        "LookUpThink": [
            ({"GAZE_TILT": -12, "GAZE_PAN": 8, "BROW_UP_LEFT": 0.6, "BROW_UP_RIGHT": 0.4,
              "NECK_TILT": -7, "NECK_ROLL": 6, "PHONE_OOH_Q": 0.3}, 2.8),
            ({"GAZE_TILT": -6, "GAZE_PAN": -6, "BROW_UP_LEFT": 0.3, "NECK_TILT": -3, "NECK_ROLL": 10}, 2.4)],
        "SlowDoubt": [
            ({"PHONE_B_M_P": 0.4, "BROW_IN_LEFT": 0.6, "BROW_IN_RIGHT": 0.6, "EYE_SQUINT_LEFT": 0.4,
              "EYE_SQUINT_RIGHT": 0.4, "NECK_PAN": 8, "NECK_ROLL": -8, "GAZE_PAN": 10}, 2.3),
            ({"PHONE_B_M_P": 0.4, "BROW_IN_LEFT": 0.6, "BROW_IN_RIGHT": 0.6, "NECK_PAN": -8,
              "NECK_ROLL": 8, "GAZE_PAN": -10}, 2.3)],
        "ChinDownHmm": [
            ({"PHONE_OOH_Q": 0.5, "BROW_DOWN_LEFT": 0.5, "BROW_DOWN_RIGHT": 0.5, "GAZE_TILT": 10,
              "NECK_TILT": 8, "NECK_ROLL": 6}, 2.8),
            ({"PHONE_OOH_Q": 0.3, "BROW_UP_LEFT": 0.5, "GAZE_PAN": 12, "NECK_TILT": 3, "NECK_ROLL": -6}, 2.4)],
    },
}

_thinking_task = None
THINK_THIRD_AFTER = 12.0  # a third gesture only if thinking lasts this long (seconds)
THINK_BUILD = (2.0, 3.0)        # first gesture: slow build-up from the idle pose
THINK_MORPH = (2.0, 3.0)        # morph from one gesture into the next
THINK_THIRD_AFTER = 12.0        # a third gesture only if thinking lasts this long (seconds)

async def thinking_loop():
    t0 = time.perf_counter()
    pool = list(EMOTES["thinking"])
    random.shuffle(pool)                                  # no repeats within one turn
    for i in range(3):
        if i == 2:                                        # third gesture only for long thinking
            wait = THINK_THIRD_AFTER - (time.perf_counter() - t0)
            if wait > 0:
                await asyncio.sleep(wait)                 # keeps holding the second pose meanwhile
        side = random.choice([-1, 1])
        for j, (params, hold) in enumerate(EMOTES["thinking"][pool[i]]):
            face, head = scale_params(params, 1.0, side)
            dur = random.uniform(*(THINK_BUILD if (i == 0 and j == 0) else THINK_MORPH))
            await asyncio.sleep(hold)                     # hold the gesture for its duration
    await asyncio.Event().wait()                          # hold the last pose until stop_thinking()


def start_thinking():
    global _thinking_task
    if _emote_task and not _emote_task.done():
        _emote_task.cancel()
    ui.log_event("thinking_start")
    _thinking_task = asyncio.create_task(thinking_loop())

async def stop_thinking():
    global _thinking_task
    if _thinking_task:
        _thinking_task.cancel()
        try:
            await _thinking_task
        except asyncio.CancelledError:
            pass
        _thinking_task = None
        ui.log_event("thinking_end")


async def speak_stream(text):
    for sentence in re.split(r'(?<=[.!?])\s+', text.strip()):
        if sentence:
            print("Saying:", sentence)
            await speak(sentence)


async def listening_loop():
    try:
        await asyncio.sleep(random.uniform(0.8, 1.5))
        while True:
            play_emote("thinking", k=0.6)
            await asyncio.sleep(random.uniform(6, 10))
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


# old head parameter -> (headpose axis, sign). Flip a sign if a movement goes the wrong way.
HEAD_MAP = {"NECK_PAN": ("yaw", 1), "NECK_TILT": ("pitch", 1), "NECK_ROLL": ("roll", 1)}
HEAD_GAIN = 1.6      # was 1.6
HEAD_MIN_K = 0.9      # head keeps 90% of its written size even at low intensity
HEAD_LIMIT = 45       # max degrees per axis

GAZE_KEYS = ("GAZE_PAN", "GAZE_TILT")
GAZE_GAIN, GAZE_MIN_K = 1.5, 0.8
FACE_LIMITS = {"GAZE_PAN": (-30, 30), "GAZE_TILT": (-20, 20)}   # everything else is clamped to 0..1

CONFLICTS = [
    ("BROW_DOWN_LEFT", "BROW_UP_LEFT"),
    ("BROW_DOWN_RIGHT", "BROW_UP_RIGHT"),
    ("SMILE_OPEN", "SMILE_CLOSED"),
]


def scale_params(params, k, side):
    """Returns (face_params, head_angles)."""
    face, head = {}, {}
    for key, val in params.items():
        if key in HEAD_MAP:
            axis, sign = HEAD_MAP[key]
            v = val * max(k, HEAD_MIN_K) * HEAD_GAIN * sign
            if key in SIDE_KEYS:
                v *= side
            head[axis] = int(round(max(-HEAD_LIMIT, min(HEAD_LIMIT, v))))
            continue
        if key in GAZE_KEYS:
            v = val * max(k, GAZE_MIN_K) * GAZE_GAIN
            if key in SIDE_KEYS:
                v *= side
            lo, hi = FACE_LIMITS[key]
        else:
            v, (lo, hi) = val * k, (0.0, 1.0)
        face[key] = round(max(lo, min(hi, v)), 3)
    for a, b in CONFLICTS:
        if a in face and b in face:
            del face[a if abs(face[a]) < abs(face[b]) else b]
    return face, head

AXES = ("yaw", "pitch", "roll")
head_sent = {a: 0 for a in AXES}     # real head position = sum of all relative moves sent
rest_head = {"yaw": 0, "pitch": 0, "roll": 0}
face_raw = {}                        # last face pose in emote parameter names (used for gliding)
face_sent = {}                       # parameter names currently on the face (used to clear leftovers)
_emote_task = None
_thinking_task = None

# ---------- low-level: snap to a pose ----------
async def reset_face():
    """Return face, head and the tracking state to neutral."""
    global face_raw, face_sent, rest_head
    # stop any gesture still running from before
    for t in (_emote_task, _thinking_task):
        if t and not t.done():
            t.cancel()
    await asyncio.sleep(0)                      # let the cancellations take effect
    try:
        await furhat.request_face_reset()       # all facial parameters back to default
        await furhat.request_face_headpose(yaw=0, pitch=0, roll=0, relative=False)   # absolute position
    except Exception as e:
        print("Face reset failed:", repr(e))
    # the Python-side bookkeeping must match the real head again
    head_sent.update({"yaw": 0, "pitch": 0, "roll": 0})
    face_raw, face_sent = {}, {}
    rest_head = {"yaw": 0, "pitch": 0, "roll": 0}

async def head_move(yaw=0, pitch=0, roll=0):
    try:
        await furhat.request_face_headpose(yaw=yaw, pitch=pitch, roll=roll, relative=True)
        head_sent["yaw"] += yaw
        head_sent["pitch"] += pitch
        head_sent["roll"] += roll
    except Exception as e:
        print("Head pose failed:", repr(e))

async def head_to(goal):
    """Go to an absolute angle (degrees) with ONE relative move."""
    delta = {a: int(round(goal.get(a, 0))) - head_sent[a] for a in AXES}
    if any(delta.values()):
        await head_move(**delta)

async def head_home():
    await head_to({})

async def _send_face(frame):
    try:
        await furhat.request_face_params(frame)
    except Exception as e:
        print("Face update failed:", repr(e))

async def show_pose(face, head):
    """Snap straight into a pose: face and head in one go. Unmentioned head axes return to the idle tilt."""
    global face_raw, face_sent
    out = convert_face_params(face) if USE_FACECORE else dict(face)
    frame = {k: 0.0 for k in face_sent if k not in out}     # clear leftovers of the previous pose
    frame.update(out)
    face_raw, face_sent = dict(face), out
    jobs = [head_to({**rest_head, **head})]
    if frame:
        jobs.append(_send_face(frame))
    await asyncio.gather(*jobs)


async def wait_emote():
    if _emote_task and not _emote_task.done():
        await asyncio.wait({_emote_task})

# ---------- idle pose ----------
async def new_rest_pose():
    """Idle: slight sideways head tilt of 1-3 degrees, never 0."""
    global rest_head
    if not COND["emotes"]:
            return
    rest_head = {"yaw": 0, "pitch": 0, "roll": random.choice([-3, -2, -1, 1, 2, 3])}
    busy = (_emote_task and not _emote_task.done()) or (_thinking_task and not _thinking_task.done())
    if not busy:
        await show_pose({}, {})


async def _play(steps, k):
    side = random.choice([-1, 1])
    for params, hold in steps:
        face, head = scale_params(params, k, side)
        await show_pose(face, head)
        await asyncio.sleep(hold)
    if _emote_task is asyncio.current_task():      # only go idle if no newer emote took over
        await show_pose({}, {})


def play_emote(category, confidence=None, k=None):
    """Starts an emote in the background (does not block speech)."""
    global _emote_task

    if not COND["emotes"]:
        return

    if _thinking_task and not _thinking_task.done():     # a pensive loop must not run under a new emote
        _thinking_task.cancel()
    if _emote_task and not _emote_task.done():
        _emote_task.cancel()

    if confidence is None:
        confidence = current_confidence
    if k is None:
        if category in ("low", "mid", "high"):
            k = scale_emote(confidence / 100, category)
        else:
            k = 0.6                                       # listening etc. without an explicit k

    name = random.choice(list(EMOTES[category]))
    ui.log_event("emote", f"{category}/{name} k={k:.2f} conf={confidence}")
    _emote_task = asyncio.create_task(_play(EMOTES[category][name], k))


def express_confidence(confidence):
    play_emote(confidence_tier(confidence), confidence)


def react_to_answer(interpretation, was_guess=False):
    """interpretation comes from recognize_answer(): yes / no / uncertain / unknown."""
    if interpretation == "no":
        play_emote("wrong" if was_guess else "no", k=0.8)
    elif interpretation == "yes":
        play_emote("yes", k=0.6 + 0.4 * current_confidence / 100)


# ---------- thinking: pensive pose, glide to a new one every 5 s ----------
THINK_SWITCH = 5.0     # seconds in each pensive expression
THINK_GLIDE = 2.0      # seconds the glide into the next one takes
async def glide(face_goal, head_goal, dur, steps=10):
    f0, h0 = dict(face_raw), dict(head_sent)
    keys = set(f0) | set(face_goal)
    h1 = {**rest_head, **head_goal}
    for i in range(1, steps + 1):
        t = i / steps
        e = t * t * (3 - 2 * t)
        face = {k: round(f0.get(k, 0.0) + (face_goal.get(k, 0.0) - f0.get(k, 0.0)) * e, 3) for k in keys}
        head = {a: h0[a] + (h1.get(a, 0) - h0[a]) * e for a in AXES}
        await show_pose(face, head)
        await asyncio.sleep(dur / steps)


async def thinking_loop():
    await wait_emote()                                   # let the reaction to the answer finish first
    names = list(EMOTES["thinking"])
    last = None
    first = True
    while True:
        random.shuffle(names)
        if names[0] == last and len(names) > 1:          # never the same expression twice in a row
            names.append(names.pop(0))
        for name in names:
            params = EMOTES["thinking"][name][0][0]      # one pose per expression
            face, head = scale_params(params, 1.0, random.choice([-1, 1]))
            if first:
                await show_pose(face, head)              # first expression snaps in
                first = False
            else:
                await glide(face, head, THINK_GLIDE)
            last = name
            await asyncio.sleep(THINK_SWITCH)

def start_thinking():
    global _thinking_task
    if not COND["emotes"]:
            return
    ui.log_event("thinking_start")
    _thinking_task = asyncio.create_task(thinking_loop())

async def stop_thinking():
    global _thinking_task
    if _thinking_task:
        _thinking_task.cancel()
        try:
            await _thinking_task
        except asyncio.CancelledError:
            pass
        _thinking_task = None
        ui.log_event("thinking_end")

        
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

        self.current_utterance_start = None
        self.last_utterance_end = None

        self.log = []
        self.log_path = None

        # start screen: one big button
        self.root.geometry("500x420")
        self.start_frame = tk.Frame(self.root)
        self.start_frame.pack(fill="both", expand=True)

        tk.Label(self.start_frame, text="Participant ID", font=("Arial", 14)).pack(pady=(20, 0))
        self.pid_var = tk.StringVar()
        tk.Entry(self.start_frame, textvariable=self.pid_var, font=("Arial", 14),
                justify="center").pack()

        tk.Label(self.start_frame, text="Version", font=("Arial", 14)).pack(pady=(20, 0))
        self.version_var = tk.StringVar(value="")            # nothing preselected
        row = tk.Frame(self.start_frame); row.pack()
        for v in ("X", "Y"):
            tk.Radiobutton(row, text=f"Version {v}", value=v, variable=self.version_var,
                        font=("Arial", 16)).pack(side="left", padx=15)

        self.start_btn = tk.Button(self.start_frame, text="Start the chat", font=("Arial", 28, "bold"),
                                state="disabled", command=self._on_start)
        self.start_btn.pack(fill="both", expand=True, padx=20, pady=20)
        self.pid_var.trace_add("write", self._check_ready)
        self.version_var.trace_add("write", self._check_ready)

    def _check_ready(self, *_):
        ok = self.version_var.get() in CONDITIONS and self.pid_var.get().strip() != ""
        self.start_btn.config(state="normal" if ok else "disabled")
    
    # ---- logging ----
    def log_event(self, kind, text=""):
        if self.t0 is None or self.log_path is None:
            return

        entry = {
            "t_seconds": round(time.perf_counter() - self.t0, 3),
            "wall_time": datetime.now().isoformat(timespec="milliseconds"),
            "event": kind,
            "text": text,
        }

        self.log.append(entry)

        with open(self.log_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["t_seconds", "wall_time", "event", "text"]
            )
            writer.writerow(entry)

    def utterance_start(self, speaker):
        now = time.perf_counter()

        # Log the pause since the previous utterance
        if hasattr(self, "last_utterance_end") and self.last_utterance_end is not None:
            pause = now - self.last_utterance_end
            self.log_event("pause", f"{speaker} starts after {pause:.3f}s")

        self.current_utterance_start = now
        self.current_speaker = speaker


    def utterance_end(self, speaker, text=""):
        now = time.perf_counter()

        if self.current_utterance_start is not None:
            duration = now - self.current_utterance_start
            self.log_event(
                f"{speaker}_utterance_duration",
                f"{duration:.3f}s | {text}"
            )

        self.last_utterance_end = now
        self.current_utterance_start = None

    # def start_new_log(self):
    #     log_dir = Path(__file__).resolve().parent / "logs"
    #     log_dir.mkdir(parents=True, exist_ok=True)

    #     timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    #     self.log_path = log_dir / f"session_log_{timestamp}.csv"

    #     self.log = []

    #     with open(self.log_path, "w", newline="", encoding="utf-8") as f:
    #         writer = csv.DictWriter(
    #             f,
    #             fieldnames=["t_seconds", "wall_time", "event", "text"]
    #         )
    #         writer.writeheader()

    #     print(f"Session log aangemaakt: {self.log_path}")
    def start_new_log(self):
        self.log_path = SESSION_DIR / "session_log.csv"
        self.log = []
        with open(self.log_path, "w", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=["t_seconds", "wall_time", "event", "text"]).writeheader()
        print(f"Session log: {self.log_path}")

    


    # ---- start screen -> chat screen ----
    def _on_start(self):
        global SESSION_ID, SESSION_DIR, COND
        pid = re.sub(r"[^A-Za-z0-9_-]", "", self.pid_var.get().strip()) or "unknown"
        ver = self.version_var.get()
        COND = {"name": ver, **CONDITIONS[ver]}

        SESSION_ID = f"{datetime.now():%Y%m%d_%H%M%S}_P{pid}_{ver}"
        SESSION_DIR = DATA_DIR / SESSION_ID
        SESSION_DIR.mkdir(parents=True, exist_ok=True)

        self.t0 = time.perf_counter()
        self.start_new_log()
        self.log_event("start")
        self.log_event("condition", f"version={ver} participant={pid} "
                                    f"emotes={COND['emotes']} verbal={COND['verbal']}")
        self.start_frame.destroy()
        self._build_chat()
        self.start_event.set()

    def _build_chat(self):
        w, h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{w//2-10}x{h-10}+{w//2-10}+0")   # right half of the screen

        # bottom bar first so it always stays visible
        bar = tk.Frame(self.root)
        bar.pack(side="bottom", fill="x", padx=50, pady=(0, 25))
        tk.Button(bar, text="Stop game", font=("Arial", 11), command=self.stop_game).pack()

        # scrollable chat area
        container = tk.Frame(self.root)
        container.pack(side="top", fill="both", expand=True, padx=10, pady=10)
        self.canvas = tk.Canvas(container, bg=CHAT_BG, highlightthickness=0)
        scrollbar = tk.Scrollbar(container, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.chat_frame = tk.Frame(self.canvas, bg=CHAT_BG)
        self.chat_window = self.canvas.create_window((0, 0), window=self.chat_frame, anchor="nw")
        self.chat_frame.bind("<Configure>",
                             lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self._wrap = 400
        self.chat_ready = True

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
            tk.Label(row, text=msg, bg=FURHAT_BG, fg=FURHAT_FG, font=("Arial", 14),
                     wraplength=self._wrap, justify="left", padx=12, pady=8).pack(side="left")
        elif speaker == "User":        # right
            tk.Label(row, text=msg, bg=USER_BG, fg=USER_FG, font=("Arial", 14),
                     wraplength=self._wrap, justify="left", padx=12, pady=8).pack(side="right")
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

# Kinds of answers or answer-types
YES = {"yes", "yeah", "correct", "it is", "indeed", "yup", "yep", "right", "sure"}
NO = {"no", "nope", "it is not", "incorrect", "it isn't", "not really"}
UNCERTAIN = {"depends", "i don't know", "not sure", "i don't remember", "kind of", "sort of", "sometimes", "maybe", "could be", "in some cases", "not necessarily"}
CORRECTION = {"i said", "i meant", "that's not what i", "misheard", "not what i said", "no i'm", "no it's", "i didn't say", "we already", "you already"}
HINT = {"think of", "think about", "hint", "starts with", "it's like", "it is like", "similar to", "something like", "narrow down", "try to", "ask more"}
# I would consider questions another type of answer, see below.
# Players could ask questions for clarification

QUESTION_PHRASES = {
    "what do you mean", "what does that mean", "what was that", "say that again",
    "can you repeat", "could you repeat", "repeat that", "i don't understand",
    "i did not understand", "i didn't get that", "what did you say", "come again",
    "pardon", "sorry what"
}

QUESTION_STARTS = (
    "what", "why", "how", "who", "which", "where", "when",
    "is", "are", "do", "does", "did", "can", "could", "would", "will", "should"
)

def looks_like_question(text, n):
    if QUESTION_PHRASES_RE.search(text):
        return True
    first = text.split()[0]
    return n >= 3 and first in QUESTION_STARTS

def compile_phrases(phrases):
    # Longest phrases first; \b stops "no" from matching inside "know" or "now".
    parts = sorted((re.escape(p) for p in phrases), key=len, reverse=True)
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)")

YES_RE = compile_phrases(YES)
NO_RE = compile_phrases(NO)
UNCERTAIN_RE = compile_phrases(UNCERTAIN)
CORRECTION_RE = compile_phrases(CORRECTION)
HINT_RE = compile_phrases(HINT)
QUESTION_PHRASES_RE = compile_phrases(QUESTION_PHRASES)

# recognize reveals:
REVEAL = {"was the answer", "is the answer", "you already guessed", "you guessed it", "you got it", "you got me"}
REVEAL_RE = compile_phrases(REVEAL)


def normalize(answer):
    text = answer.lower().strip().replace("’", "'")
    text = re.sub(r"[^\w\s'-]", " ", text)
    return re.sub(r"\s+", " ", text).strip()

def classify_turn(heard):
    text = normalize(heard)

    n = len(text.split())
    if n == 0:
        return ("unknown")  # no words = unknown
    if REVEAL_RE.search(text):
        return "reveal"         # recognize when the answer was revealed (game has ended)
    if CORRECTION_RE.search(text):
        return "correction" # player is making a correction
    if HINT_RE.search(text):
        return "hint"       # player is providing a hint, usually because the model is lost or going in a wrong direction
    if looks_like_question(text, n):
        return "question"       # player is asking a question
    
    base = recognize_answer(heard)        # yes/no/uncertain/unkown
    if base in ("yes", "no"):
        return base if n <= 4 else "elaborated"
    return base

def recognize_answer(answer):

    text = normalize(answer)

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
import difflib

ALL_TOPICS = ["celebrity", "fictional_character", "animal", "object"]
TOPIC_KEYWORDS = {
    "celebrity": ["celebrity", "real person", "famous person", "real human"],
    "fictional_character": ["fictional character", "fictional"],
    "animal": ["animal"],
    "object": ["object", "thing"],
}

def check_topic(tag, question):
    """Accept the model's topic tag only if the question really mentions that topic."""
    if tag == "none":
        return None
    q = question.lower()
    return tag if any(k in q for k in TOPIC_KEYWORDS[tag]) else None

FACT_WEIGHT = {"yes": 1.0, "no": 0.5, "elaborated": 0.25, "hint": 0.25, "uncertain": 0.25} 
# We give weights to different facts, so that they do not all influence the confidence equally
# We base this on the type of answer that was given and how much that is contributing to progressing in the guessing task
NEUTRAL = {"correction", "question", "unknown"}
RECONSIDER = 0.5        # share of the abandoned direction's support that is lost

def same_direction(a, b):
    if not a or not b:
        return True
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio() >= 0.5

class GameState:

    """This object holds the state of the game: topics, confidence, facts and more.
    It helps us keep track of the search space and logic, so that we can calculate confidence
    """

    def __init__(self):
        self.topics = set(ALL_TOPICS)
        self.facts = []
        self.fact_weight = 0.0
        self.pending_topic = None # topic the robot asked about last turn
        self.pending_guess = False
        self.stall = 0
        self.guess_count = 0
        self.needs_hint = False
        # self.penalty = 0.0
        self.wrong_guesses = 0
        self.direction = ""
        self.support = 0.0
        self.prev = None
        self.confidence = 0
        self.questions = 0     # ordinary answered questions this round
        self.won = False


RATE = 0.35 # how fast the confidence goes up (higher is faster) 0.25 was too slow, 0.4 was slightly quick imo

def score_conf(s):

    topic_part = 10 * (len(ALL_TOPICS) - len(s.topics))   # score goes up with 0-30 points based on the amount of relevant topics
    fact_part = 70 * (1 - math.exp(-RATE * s.fact_weight)) # How the remaining 70 points are distributed based on player's answers
    
    return max(0, min(100, round(topic_part + fact_part))) # add together and return score between 0 and 100
#     # evidence = s.fact_weight + TOPIC_EVIDENCE * (len(ALL_TOPICS) - len(s.topics))
#     # return round(100 * (1 - math.exp(-K * evidence)))

STALL_LIMIT = 3       # turns without progress before the stall counts
STALL_DECAY = 0.92    # evidence multiplier per stalled turn beyond the limit

def snapshot(s): 
    """capturing state, so we can keep track of the previous state"""
    return dict(topics=set(s.topics), facts=list(s.facts), fact_weight=s.fact_weight,
                support=s.support, direction=s.direction)

def restore(s, snap): 
    """Restore previous state"""
    s.topics = set(snap["topics"]); s.facts = list(snap["facts"])
    s.fact_weight = snap["fact_weight"]; s.support = snap["support"]
    s.direction = snap["direction"]

def update_state(s, heard, result):
    kind = classify_turn(heard)
    new_dir = result.direction.strip()
    snap = snapshot(s)

    # 1. Revealed answer (indicates end of game)
    if kind == "reveal":
        s.won = True

    # 2. Rejected guess (any answer containing a "no")
    elif s.pending_guess and kind != "question" and recognize_answer(heard) == "no":
        s.wrong_guesses += 1
        s.fact_weight *= 0.6
        s.support, s.direction = 0.0, ""
        s.prev = snap

    # 3. Neutral turns: no credit, no stall change
    elif kind in NEUTRAL:
        if kind == "correction" and s.prev is not None:
            restore(s, s.prev)          # undo the previous turn's credit
            s.prev = None               # undo only once
        if not same_direction(s.direction, new_dir):
            s.direction, s.support = new_dir, 0.0

    # 4. Answer to a guess that was not a rejection (e.g. "yes")
    elif s.pending_guess:
        s.won = recognize_answer(heard) == "yes"
        s.prev = snap

    # 5. Ordinary answer
    else:
        s.questions += 1 # normal question was asked so increment the count of questions
        removed, t = 0, s.pending_topic
        if t in s.topics and kind in ("yes", "no"):
            if kind == "yes":
                removed = len(s.topics) - 1; s.topics = {t}
            elif len(s.topics) > 1:
                s.topics.discard(t); removed = 1

        fact = result.new_fact.strip().lower()
        credited = removed == 0 and fact != "none" and fact not in s.facts
        if credited:
            s.facts.append(fact)
            gained = FACT_WEIGHT.get(kind, 0.0)
            s.fact_weight += gained
            s.support += gained

        if not same_direction(s.direction, new_dir):
            if kind == "no":                # abandoned direction, i.e. Furhat has 'changed its mind' and reconsiders potential candidates
                s.fact_weight = max(0.0, s.fact_weight - RECONSIDER * s.support)
                s.support = 0.0
            s.direction = new_dir
        elif not s.direction:
            s.direction = new_dir

        progressed = removed > 0 or (kind in ("yes", "hint") and credited)
        if progressed:
            s.stall = 0
        else:
            s.stall += 1
            if s.stall > STALL_LIMIT:
                s.fact_weight *= STALL_DECAY
        s.prev = snap

    s.needs_hint = s.stall >= STALL_LIMIT and (s.stall - STALL_LIMIT) % 3 == 0
    s.pending_topic = check_topic(result.topic_asked, result.content)
    s.pending_guess = result.is_guess
    if result.is_guess:
        s.guess_count += 1
    s.confidence = score_conf(s)
    return kind

# ------------------------------------------------------------------ Thresholds and status
MIN_GUESS_CONF = 85
MAX_GUESSES = 5
MAX_QUESTIONS = 25

def guess_threshold(s):
    thr = MIN_GUESS_CONF + 3 * s.wrong_guesses      # fewer guesses left -> be pickier
    thr -= 2 * max(0, s.questions - 15)             # but don't let a long game drag on
    return max(60, min(95, thr))

import copy

def status_line(s):
    left = MAX_GUESSES - s.wrong_guesses
    thr = guess_threshold(s)
    verbal_confidence = VERBAL_CONFIDENCE[confidence_tier(s.confidence)] if COND["verbal"] else ""

    if s.confidence >= thr:
        advice = "You may make ONE specific final guess if you have a concrete candidate."
    else:
        advice = "Do NOT make a final guess yet: set is_guess to false and ask a yes/no question."

    if s.needs_hint:
        advice += " You seem stuck: ask the player for a small hint." # Prompt LLM to ask for a hint when it seems lost

    return (f"your confidence is {s.confidence}%, guess threshold {thr}%, "
            f"guesses left {left}. {verbal_confidence} {advice} Never mention these numbers aloud.")



async def retry(heard, note):
    history.pop(); history.pop()          # drop the rejected reply and the user message (ask_llm re-adds it)
    return await ask_llm(heard, note)

async def ask_with_gate(heard, state, first_turn=False):
    note = status_line(state)

    if first_turn:
        note += (
            " This is the beginning of a new game. "
            "The player has only indicated that they are ready. "
            "You have NOT asked a question yet. "
            "Do not say the player failed to answer a question. "
            "Ask your first simple yes/no question."
        )

    result = await ask_llm(heard, note)
    trial = copy.deepcopy(state)
    update_state(trial, heard, result)    # what the score WOULD be after this answer
    thr = guess_threshold(trial)

    if result.is_guess and trial.confidence < thr:
        ui.log_event("guess_blocked", f"conf={trial.confidence} thr={thr}: {result.content}")
        result = await retry(heard,
            f"confidence {trial.confidence}%, guess threshold {thr}%. You are NOT allowed to guess yet. "
            "Set is_guess to false and ask another yes/no question that narrows down your candidates.")
        if result.is_guess:
            ui.log_event("guess_gate_overridden", result.content)   # accept after one retry; never loop

    elif (not result.is_guess and trial.questions >= MAX_QUESTIONS
          and state.wrong_guesses < MAX_GUESSES and result.candidates):
        ui.log_event("guess_forced", f"questions={trial.questions}")
        result = await retry(heard,
            "You have asked many questions. Make your single best final guess now and set is_guess to true.")
    return result

def reset_round():
    history[:] = [{"role": "system", "content": system_prompt}]
    return GameState()

async def ask_replay():
    for _ in range(2):
        heard = await listen_once()
        if not heard:
            continue
        ui.add_message("User", heard)
        kind = recognize_answer(heard)
        if kind == "yes":
            return True
        if kind == "no" or re.search(r"\b(goodbye|goodnight|bye)\b", heard.lower()):
            return False
    return False

# ------------------------------------------------------------------ expressing confidence
def confidence_tier(score):
    if score < 40:
        return "low"
    if score < 75:
        return "mid"
    return "high"

# VERBAL_CONFIDENCE ={
#     "low": "You are not close to the answer yet. Express doubt by adding pauses, fillers and words that express uncertainty. For example, occasionally use words such as 'maybe', 'perhaps', 'It's possible', 'There is a chance' when it is appropriate. Reveal some of your thinking direction or thinking process or phrases that show hesitation. Be short and doubtful in your responses and questions without too much excitement. Always respond with one or two short spoken sentences. Always ask a simple yes/no question at the end of your response.",
#     "mid": "You are getting closer to the answer. Carefully express more confidence and show some excitement or enthusiasm in your questions and responses. Use words and phrases that express that your are close to confidence, such as: 'I think', 'Most likely', 'I am pretty sure' or 'I'm almost certain'. Occasionally mention what you have ruled out or confirmed with sentences as 'it is definitely not' or 'it has to be'. Always respond with one or two short spoken sentences. Always ask a simple yes/no question at the end of your response.",
#     "high": "You are close to the answer. Clearly express confidence and show high excitement and enthusiasm in your questions and responses. Express confidence by sharing your logic, for example: 'it is an animal that lives in water, but not a fish. so it must be...' and through the use of words and phrases such as 'Definitely', 'for sure', 'I'm certain', 'I'm positive'. Always respond with one or two short spoken sentences. Always ask a simple yes/no question at the end of your response."
# }

VERBAL_CONFIDENCE = {
    "low": (
        "Remark: a hesitant thought, about 5 to 10 words, with at most one hedging word. "
        "Question: one broad, simple yes/no question. "
        "Do not name any specific answer."
    ),
    "mid": (
        "Remark: a short, upbeat note on what you have learned so far, about 5 to 10 words. "
        "Question: one focused yes/no question on your current direction. "
        "Do not name any specific answer yet."
    ),
    "high": (
        "Remark: a short, excited note that shows you are nearly there, about 5 to 10 words. "
        "Question: one yes/no question about a distinctive trait that would settle it. "
        "Do not name any specific answer unless the status says you may guess."
    ),
}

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

    direction: str = Field(description="Short label (1-4 words) for the idea your current question is testing. Keep it identical while exploring the same idea; change it only when you abandon that idea.")

    is_guess: bool = Field(description="True only if 'content' proposes a specific final answer.")

        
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
    ui.utterance_start("furhat")

    await furhat.request_speak_text(text, wait=True)

    ui.log_event("furhat_speak_end", shown)
    ui.utterance_end("furhat", shown)

async def listen_once():
    await set_led(LED_LISTENING)
    ui.log_event("listen_start")
    await new_rest_pose()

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
        heard = result.get("text", "").strip()
        if heard:
            ui.utterance_end("user", heard)
        return heard

    return ""


def on_hear_start(event):
    ui.utterance_start("user")

# ------------------------------------------------------------------ Logging
def log_turn(turn, heard, kind, state, result, before, llm_s, round_no):
    topic_part = 10 * (len(ALL_TOPICS) - len(state.topics))
    fact_part = 70 * (1 - math.exp(-RATE * state.fact_weight))
    thr = guess_threshold(state)
    print(f"\n[turn {turn}] heard={heard!r} kind={kind}")
    print(f"  confidence {before} -> {state.confidence}  (topics {topic_part} + facts {fact_part:.1f})")
    print(f"  fact_weight={state.fact_weight:.2f} support={state.support:.2f} stall={state.stall} "
          f"questions={state.questions} direction={state.direction!r}")
    print(f"  guesses: asked={state.guess_count} wrong={state.wrong_guesses} threshold={thr} "
          f"is_guess={result.is_guess} needs_hint={state.needs_hint}")
    print(f"  topics={sorted(state.topics)} pending_topic={state.pending_topic} new_fact={result.new_fact!r}")
    print(f"  llm {llm_s:.1f}s | says: {result.content}")
    ui.log_event("turn", json.dumps({
        "turn": turn, "heard": heard, "kind": kind, "conf_before": before, "conf_after": state.confidence,
        "fact_weight": round(state.fact_weight, 2), "stall": state.stall, "direction": state.direction,
        "wrong_guesses": state.wrong_guesses, "is_guess": result.is_guess, "llm_s": round(llm_s, 2),
    }))
    with open(SESSION_DIR / "replay.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "session": SESSION_ID, "round": round_no, "turn": turn,
            "heard": heard, "kind": kind,
            "conf_before": before, "conf_after": state.confidence,
            "result": result.model_dump(),
        }) + "\n")
        

# ------------------------------------------------------------------ 
# game
async def game():
    # global CONFIDENCE
    global current_confidence
    round_no = 1
    state = GameState()
    await furhat.connect()
    await reset_face()      # reset face to defaullt pose
    furhat.add_handler(Events.response_hear_start, on_hear_start)

    # await asyncio.gather(
    #     furhat.request_face_config(visibility=True, microexpressions=False),
    #     furhat.request_gesture_start("BigSmile", wait=False),
    #     furhat.request_voice_config(name="Niamh-Neural")
    # )

    setup = [
    furhat.request_face_config(visibility=True, microexpressions=False),
    furhat.request_voice_config(name="Niamh-Neural"),
]
    if COND["emotes"]:
        setup.append(furhat.request_gesture_start("BigSmile", wait=False))
    await asyncio.gather(*setup)

    await new_rest_pose()
    last_was_guess, prev_guesses = False, 0
    try:
        # greeting = """
        # <speak>
        #     Hi! Welcome to 'Who Am I with Furhat'.
        #     Take a celebrity, <prosody pitch="high">fictional character</prosody>, animal or object in mind and I will try to guess it.
        #     Let me know when you are ready to start!
        # </speak>
        # """
        state = reset_round() # Start with empty round
        ui.log_event("trial_start", f"Trial {round_no}")

        greeting = """
                    Hi, I'm Lisa! Let's play a game of “Who am I”! 
                    Take any celebrity, fictional character, animal or object in mind and I will try to guess it.
                    Let me know when you are ready to start!
                """
        print("Saying: ", greeting)
        # await speak(greeting)
        await speak_stream(greeting)
        turn = 0
        First = True
        while True:
            # new_rest_pose()
            heard = await listen_once()
            print("Heard: ", heard)
            # try:
            #     play_emote(heard)
            # except:
            #     pass
            if not heard:
                continue
            ui.add_message("User", heard)
            ui.log_event("user_speech", heard)
            if "goodbye" in heard.lower():
                await speak("Goodbye!")
                break
            first_turn = First

            if first_turn:
                play_emote("greeting")
                First = False
            else:
                react_to_answer(recognize_answer(heard), was_guess=last_was_guess)
           
            # play_emote("listening", k=0.6)            # thinking while the LLM generates
            
            start_thinking()
            t0 = time.perf_counter()

            try:
                result = await ask_with_gate(heard, state, first_turn=first_turn)
            finally:
                await stop_thinking()

            llm_s = time.perf_counter() - t0

            before = state.confidence

            if first_turn:
                # Register Furhat's first question, without treating readiness as an answer.
                state.pending_topic = check_topic(result.topic_asked, result.content)
                state.pending_guess = result.is_guess
                state.direction = result.direction.strip()
                kind = "start"
            else:
                kind = update_state(state, heard, result)

            current_confidence = state.confidence
           
            # interpretation = update_state(state, heard, result)
            # current_confidence = state.confidence
            # was_guess = state.pending_guess           # capture BEFORE update_state overwrites it

            # kind = update_state(state, heard, result)
            current_confidence = state.confidence
            print("current confidence: ", current_confidence)
            turn += 1
            log_turn(turn, heard, kind, state, result, before, llm_s, round_no)
            # react_to_answer(heard, state.confidence, was_guess=was_guess)
            if state.wrong_guesses >= MAX_GUESSES:
                await speak_stream("I'm out of guesses, you win this round! Who were you?")
                state = reset_round() # Reset game when Furhat is out of guesses and start over
                turn = 0
                round_no += 1 
                ui.log_event("trial_start", f"Trial {round_no}")
                continue

            await asyncio.sleep(1.5)
            await wait_emote()
            express_confidence(current_confidence)    # Add expression 
            # await speak(result.content)             # speak response
            # await speak_stream(result.content)
            if state.won:
                await speak("Yay, I got it!")
                await speak("Do you want to play another round?") # Ask for a new game
                if not await ask_replay():
                    await speak("Okay, thanks for playing! Goodbye!") # No new game -> Goodbye!
                    break
                # Reset the game when Furhat has won, reset turn counter and increment round counter
                state = reset_round()
                turn = 0
                round_no += 1 
                ui.log_event("trial_start", f"Trial {round_no}")
                await speak_stream("Great! Think of something new and tell me when you're ready.") 
                # New game -> Great, pick something new!
            else:
                await speak_stream(result.content)             # speak response

    finally:
        await stop_thinking()
        await asyncio.sleep(0.1)       # let a request in flight finish before moving the head home
        try:
            # await head_home()
            # await furhat.request_face_reset()
            await reset_face()
            await furhat.request_listen_stop()
        except Exception:
            pass
        await furhat.disconnect()
#correct

async def main():
    # LOAD CONFIG:
    cfg = load_config()
    for attempt in range(3):
        init_client(cfg)
        error = await check_llm()
        if error is None:
            break
        if not messagebox.askretrycancel("Cannot reach the model server",
                f"{error}\n\nCheck the address, your key, and that you are on the campus network or VPN.\n"
                "Retry will let you enter the settings again."):
            return
        cfg = load_config(force_prompt=True)
    else:
        return
    
    # The application:
    # warm_task = asyncio.create_task(warm_up())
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
        import traceback
        if not game_task.done():          # stopped by the user -> cancel the game
            game_task.cancel()
        try:
            await game_task
        except asyncio.CancelledError:
            pass

        except Exception as e:
            print("Game error:", repr(e))
            traceback.print_exc()
            ui.log_event("error", repr(e))
        stop_wait.cancel()

    # ui.save_log("session_log.csv")
    ui.running = False
    await asyncio.gather(ui_task, return_exceptions=True)
    try:
        ui.root.destroy()
    except tk.TclError:
        pass


if __name__ == "__main__":
    asyncio.run(main())
    
    # asyncio.run(test_all_emotes())
    # asyncio.run(test())
    # asyncio.run(test_nodding())  # emotes at low-confidence strength
    """Run in a cell: await test_features()
    Answer per item: y = works, n = nothing visible, s = weak/subtle, r = replay, or type a note."""

    # asyncio.run(test_features())
    pass


    