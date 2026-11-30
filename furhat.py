from furhat_realtime_api import AsyncFurhatClient, Events
import asyncio
import csv
import re
import time
import tkinter as tk
from datetime import datetime
import ollama
import random
import os, requests
from dotenv import load_dotenv
import json, os, pathlib, sys
from tkinter import simpledialog, messagebox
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


DATA_DIR = pathlib.Path.home() / "WhoAmI_data"
DATA_DIR.mkdir(exist_ok=True)
SESSION_ID = datetime.now().strftime("%Y%m%d_%H%M%S")
SESSION_DIR = DATA_DIR / SESSION_ID
SESSION_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = DATA_DIR / "config.json"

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
# async def warm_up():
#     try:
#         await client.chat(
#             model=MODEL,
#             messages=[history[0], {"role": "user", "content": "hi"}],
#             keep_alive="30m",
#             options={"num_predict": 1, "num_ctx": 4096, "num_thread": NUM_THREADS},
#         )
#     except Exception as e:
#         print("Warm-up failed:", repr(e))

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


# FaceCore migration: BasicParams -> ARKitParams / CharParams
# NECK_* and combined EXPR_* parameters are preserved.

# Old BasicParams -> FaceCore ARKitParams / CharParams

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

        # Head movement is handled separately.
        if key in HEAD_KEYS:
            continue

        # Convert gaze into ARKit eye directions.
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

        replacements = FACECORE_MAP.get(key, {key: 1.0})

        for new_key, multiplier in replacements.items():
            result[new_key] = max(
                result.get(new_key, 0.0),
                value * multiplier
            )

    return result



current_confidence = 0

EMOTES = {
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
        "ThinkingPout": [({"PHONE_OOH_Q": 0.35, "GAZE_PAN": 9, "GAZE_TILT": -6,
                           "BROW_UP_LEFT": 0.3, "BROW_DOWN_RIGHT": 0.2, "NECK_ROLL": 5}, 2.4)],
        "LipPurse": [({"PHONE_B_M_P": 0.45, "BROW_DOWN_LEFT": 0.25, "BROW_DOWN_RIGHT": 0.25,
                       "GAZE_PAN": -8, "GAZE_TILT": -4}, 1.6),
                     ({"PHONE_B_M_P": 0.2, "GAZE_PAN": 0, "GAZE_TILT": -6, "NECK_ROLL": -4}, 1.4)],
        "LookUpThink": [({"GAZE_TILT": -9, "GAZE_PAN": 5, "BROW_UP_LEFT": 0.5, "BROW_UP_RIGHT": 0.3,
                          "NECK_TILT": -3, "SMILE_CLOSED": 0.15}, 2.2)],
    },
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
            play_emote("thinking", k=0.6)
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

SIDE_KEYS = ("GAZE_PAN", "NECK_ROLL", "NECK_PAN")   # mirrored randomly left/right

# old head parameter -> (headpose axis, sign). Flip a sign if a movement goes the wrong way.
HEAD_MAP = {"NECK_PAN": ("yaw", 1), "NECK_TILT": ("pitch", 1), "NECK_ROLL": ("roll", 1)}
HEAD_GAIN = 1.6        # head movement size multiplier
HEAD_MIN_K = 0.75      # head never drops below 75% of its written size
HEAD_LIMIT = 30        # max degrees per axis

GAZE_KEYS = ("GAZE_PAN", "GAZE_TILT")
GAZE_GAIN, GAZE_MIN_K = 1.5, 0.8
GAZE_AS_LOOK = False   # set True if GAZE_PAN / GAZE_TILT don't work in your test: uses LOOK_* instead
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
            if GAZE_AS_LOOK:                                   # convert to eye-direction parameters
                amount = round(min(1.0, abs(v) / 20), 3)
                name = (("LOOK_RIGHT" if v > 0 else "LOOK_LEFT") if key == "GAZE_PAN"
                        else ("LOOK_UP" if v > 0 else "LOOK_DOWN"))
                face[name] = max(face.get(name, 0), amount)
                continue
            lo, hi = FACE_LIMITS[key]
        else:
            v, (lo, hi) = val * k, (0.0, 1.0)
        face[key] = round(max(lo, min(hi, v)), 3)
    for a, b in CONFLICTS:
        if a in face and b in face:
            del face[a if abs(face[a]) < abs(face[b]) else b]
    return face, head


FPS = 25
SMOOTH = 0.18          # fraction of the remaining distance covered per frame (lower = slower/smoother)
SMOOTH_HEAD = 0.5    # head reaches its target quicker than the face
face_now = {}          # values currently on the face
face_target = {}       # values we are gliding towards (missing key = back to 0)

AXES = ("yaw", "pitch", "roll")
head_target = {a: 0 for a in AXES}      # where the head should be (degrees)
head_eased = {a: 0.0 for a in AXES}     # where the easing currently is
head_sent = {a: 0 for a in AXES}        # total degrees actually sent = the head's real position

async def head_move(yaw=0, pitch=0, roll=0):
    """One relative move. head_sent is only updated when the call succeeded."""
    try:
        await furhat.request_face_headpose(yaw=yaw, pitch=pitch, roll=roll, relative=True)
        head_sent["yaw"] += yaw; head_sent["pitch"] += pitch; head_sent["roll"] += roll
    except Exception as e:
        print("Head pose failed:", repr(e))

async def head_home():
    """Move the head back to where it started, and clear the targets."""
    await head_move(-head_sent["yaw"], -head_sent["pitch"], -head_sent["roll"])
    for a in AXES:
        head_target[a] = 0
        head_eased[a] = 0.0

async def send_head_step():
    """Ease towards head_target and send only the integer difference to what was already sent."""
    for a in AXES:
        cur, tgt = head_eased[a], head_target[a]
        head_eased[a] = tgt if abs(tgt - cur) < 0.5 else cur + (tgt - cur) * SMOOTH_HEAD
    want = {a: round(head_eased[a]) for a in AXES}
    delta = {a: want[a] - head_sent[a] for a in AXES}
    if any(delta.values()):
        await head_move(**delta)

async def face_loop():
    delay = 1 / FPS
    while True:
        frame = {}
        for key in set(face_now) | set(face_target):
            cur = face_now.get(key, 0.0)
            tgt = face_target.get(key, 0.0)
            s = SMOOTH_HEAD if key in GAZE_KEYS else SMOOTH
            new = tgt if abs(tgt - cur) < 0.01 else cur + (tgt - cur) * s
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
        await send_head_step()
        await asyncio.sleep(delay)

rest_head = {"yaw": 0, "pitch": 0, "roll": 0}

def new_rest_pose():
    """Idle pose: slight sideways head tilt of 1-3 degrees, never 0."""
    global rest_head
    rest_head = {"yaw": 0, "pitch": 0, "roll": random.choice([-3, -2, -1, 1, 2, 3])}
    if not (_emote_task and not _emote_task.done()):
        head_target.update(rest_head)

async def _play(steps, k):
    side = random.choice([-1, 1])
    try:
        for params, hold in steps:
            face, head = scale_params(params, k, side)
            face_target.clear()
            face_target.update(face)
            head_target.update(rest_head)       # axes the step doesn't mention return to the idle tilt
            head_target.update(head)
            await asyncio.sleep(hold)
    finally:
        if _emote_task is asyncio.current_task():   # only if no newer emote took over
            face_target.clear()
            head_target.update(rest_head)           # back to the idle tilt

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
    # ui.log_event("emote", f"{category}/{name} k={k:.2f} conf={confidence}")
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
    verbal_confidence = VERBAL_CONFIDENCE[confidence_tier(s.confidence)]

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

async def ask_with_gate(heard, state):
    result = await ask_llm(heard, status_line(state))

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
    await asyncio.gather(
        furhat.request_face_config(visibility=True, microexpressions=False),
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
        state = reset_round() # Start with empty round

        greeting = """
                    Hi, I'm Lisa! Let's play a game of “Who am I”! 
                    Take any celebrity, fictional character, animal or object in mind and I will try to guess it.
                    Let me know when you are ready to start!
                """
        print("Saying: ", greeting)
        # await speak(greeting)
        await speak_stream(greeting)
        turn = 0
        while True:
            new_rest_pose()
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

            play_emote("listening", k=0.6)            # thinking while the LLM generates

            was_guess = state.pending_guess           # capture BEFORE update_state overwrites it
            t0 = time.perf_counter()
            result = await ask_with_gate(heard, state)
            llm_s = time.perf_counter() - t0

            before = state.confidence
            kind = update_state(state, heard, result)
            current_confidence = state.confidence
            print("current confidence: ", current_confidence)
            turn += 1
            log_turn(turn, heard, kind, state, result, before, llm_s, round_no)
            react_to_answer(heard, state.confidence, was_guess=was_guess)

            if state.wrong_guesses >= MAX_GUESSES:
                await speak_stream("I'm out of guesses, you win this round! Who were you?")
                state = reset_round() # Reset game when Furhat is out of guesses and start over
                turn = 0; round_no += 1 # reset turn counter, increment round counter
                continue

            await asyncio.sleep(1.5)
            await express_confidence(current_confidence)    # Add expression 
            # await speak(result.content)             # speak response
            await speak_stream(result.content)
            if state.won:
                if "again" not in result.content.lower():
                    await speak("Do you want to play another round?") # Ask for a new game
                if not await ask_replay():
                    await speak("Okay, thanks for playing! Goodbye!") # No new game -> Goodbye!
                    break
                state = reset_round(); turn = 0; round_no += 1 # Reset the game when Furhat has won, reset turn counter and increment round counter
                await speak_stream("Great! Think of something new and tell me when you're ready.") 
                # New game -> Great, pick something new!

    finally:
        face_task.cancel()
        try:
            # await furhat.request_face_reset()
            await head_home()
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

async def test_face(raw=True, emotes=True, categories=None, k=1.0, pause=1.0):
    """Run in a notebook cell: await test_face()
    categories: e.g. ["thinking", "wrong"], or None for all.
    k: emote intensity to test (try 1.0, then 0.3 to see low-confidence scaling)."""
    global ui, _emote_task

    class _StubUI:                       # play_emote/_play expect a ui for logging
        def log_event(self, *a, **kw): pass
    if ui is None:
        ui = _StubUI()

    await furhat.connect()
    await furhat.request_face_config(visibility=True, microexpressions=False)  # no built-in movement masking yours
    await furhat.request_face_reset()

    async def hold(params, label, secs=0.7):
        print("  ", label, params)
        await furhat.request_face_params(params)
        await asyncio.sleep(secs)

    try:
        # ---------- 1. RAW: values sent directly, no easing or scaling ----------
        if raw:
            print("NOD (NECK_TILT)")
            for _ in range(3):
                await hold({"NECK_TILT": 15}, "down?")
                await hold({"NECK_TILT": -10}, "up?")
            await hold({"NECK_TILT": 0}, "neutral")

            print("SHAKE (NECK_PAN)")
            for _ in range(3):
                await hold({"NECK_PAN": 20}, "left/right", 0.5)
                await hold({"NECK_PAN": -20}, "right/left", 0.5)
            await hold({"NECK_PAN": 0}, "neutral")

            print("TILT (NECK_ROLL)")
            await hold({"NECK_ROLL": 15}, "roll +", 1.2)
            await hold({"NECK_ROLL": -15}, "roll -", 1.2)
            await hold({"NECK_ROLL": 0}, "neutral")

            print("GAZE (GAZE_PAN / GAZE_TILT / LOOK_*)")
            await hold({"GAZE_PAN": 20}, "gaze pan +", 1.2)
            await hold({"GAZE_PAN": -20}, "gaze pan -", 1.2)
            await hold({"GAZE_PAN": 0, "GAZE_TILT": 15}, "gaze tilt +", 1.2)
            await hold({"GAZE_TILT": -15}, "gaze tilt -", 1.2)
            await hold({"GAZE_TILT": 0, "LOOK_LEFT": 1.0}, "LOOK_LEFT", 1.2)
            await hold({"LOOK_LEFT": 0.0, "LOOK_UP": 1.0}, "LOOK_UP", 1.2)
            await hold({"LOOK_UP": 0.0}, "neutral")

            print("HEADPOSE (request_face_headpose)")
            for kwargs in ({"pitch": 15}, {"pitch": -10}, {"yaw": 20}, {"yaw": -20}, {"roll": 15}):
                print("  ", kwargs)
                await furhat.request_face_headpose(
                    yaw=kwargs.get("yaw", 0), pitch=kwargs.get("pitch", 0),
                    roll=kwargs.get("roll", 0), relative=True)
                await asyncio.sleep(1.0)
            await furhat.request_face_headpose(yaw=0, pitch=0, roll=0, relative=True)
            await furhat.request_face_reset()
            await asyncio.sleep(0.5)

        # ---------- 2. EMOTES: through your real code path ----------
        if emotes:
            face_task = asyncio.create_task(face_loop())
            new_rest_pose()
            try:
                for category, group in EMOTES.items():
                    if categories and category not in categories:
                        continue
                    for name, steps in group.items():
                        print(f"{category}/{name}  (k={k})")
                        await _play(steps, k)               # runs the steps, easing via face_loop
                        face_target.clear()
                        face_target.update(rest_pose)       # back to the rest tilt
                        await asyncio.sleep(pause)
            finally:
                face_task.cancel()
    finally:
        await furhat.request_face_reset()
        await furhat.request_face_config(microexpressions=True)
        await furhat.disconnect()


async def test():
    await furhat.connect()

    # await furhat.request_gesture_start("Shake")
    # print("shake")
    # await asyncio.sleep(10)
    # await furhat.request_face_params({"NECK_TILT": 15, "NECK_ROLL": 15, "GAZE_PAN": 12})
    # print("custom")
    # await asyncio.sleep(20)
    # await furhat.request_face_params({"NECK_TILT": 0, "NECK_ROLL": 0, "GAZE_PAN": 0})
    await test_face(pause=3)                                   # everything
    await test_face(raw=False, categories=["wrong"],pause=3)    # only the wrong-guess emotes
    await test_face(raw=False, k=0.3)


async def test_all_emotes():
    print("\n" + "=" * 50)
    print("FURHAT FACECORE EMOTE TEST")
    print("=" * 50)
    await furhat.connect()

    await furhat.request_gesture_start("Shake")
    print("shake")
    await asyncio.sleep(5)
    global _emote_task

    for category, expressions in EMOTES.items():

        print(f"\n### CATEGORY: {category.upper()} ###")

        for name, steps in expressions.items():

            print(f"\n[TEST] {category}/{name}")

            for i, (params, hold) in enumerate(steps, 1):
                converted = convert_facecore_params(
                    scale_params(params, 1.0, 1)
                )

                print(f"  STEP {i}/{len(steps)}")
                print(f"  Original: {params}")
                print(f"  FaceCore: {converted}")
                print(f"  Duration: {hold}s")

            play_emote(category, confidence=100, k=1.0)

            if _emote_task:
                await _emote_task

            print(f"[OK] Finished {category}/{name}")

            await asyncio.sleep(0.5)

    print("\nALL EMOTES TESTED")
    new_rest_pose()


async def test_facecore_api():
    await furhat.connect()
    print("\n===== FACECORE API TEST =====")

    # Test 1: Eyebrow
    print("[1] Raising eyebrows")
    await furhat.request_face_params({
        "BROW_OUTER_UP_LEFT": 0.9,
        "BROW_OUTER_UP_RIGHT": 0.9
    })
    await asyncio.sleep(2)

    # Test 2: Eyes
    print("[2] Looking upwards")
    await furhat.request_face_params({
        "EYE_LOOK_UP_LEFT": 0.8,
        "EYE_LOOK_UP_RIGHT": 0.8
    })
    await asyncio.sleep(2)

    # Test 3: Smile
    print("[3] Smiling")
    await furhat.request_face_params({
        "MOUTH_SMILE_LEFT": 0.8,
        "MOUTH_SMILE_RIGHT": 0.8
    })
    await asyncio.sleep(2)

    # Test 4: Head tilt
    print("[4] Tilting head")
    await furhat.request_face_headpose(
        yaw=0,
        pitch=0,
        roll=15,
        relative=True
    )
    await asyncio.sleep(2)

    # Test 5: Nod
    print("[5] Nodding")
    await furhat.request_face_headpose(
        yaw=0,
        pitch=12,
        roll=0,
        relative=True
    )
    await asyncio.sleep(1)

    await furhat.request_face_headpose(
        yaw=0,
        pitch=-8,
        roll=0,
        relative=True
    )
    await asyncio.sleep(1)

    # Reset
    print("[6] Resetting")

    await furhat.request_face_reset()
    await asyncio.sleep(0.5)

    await furhat.request_face_headpose(
        yaw=0,
        pitch=0,
        roll=0,
        relative=True
    )

    print("===== TEST COMPLETE =====")

# await main()

async def test_nodding():
    print("\n===== REPEATED HEADPOSE TEST =====")
    await furhat.connect()
    await furhat.request_attend_user(None)
    await asyncio.sleep(0.5)
    # IMPORTANT: Pause face_loop and other head-control tasks
    # while running this test.

    print("Starting repeated nod test")

    await furhat.request_attend_user(None)

    for i in range(5):

        print(f"Nod {i+1}: down")

        await furhat.request_face_headpose(
            yaw=0, pitch=15, roll=0,
            relative=True
        )
        await asyncio.sleep(1.5)

        print(f"Nod {i+1}: up")

        await furhat.request_face_headpose(
            yaw=0, pitch=-10, roll=0,
            relative=True
        )
        await asyncio.sleep(1.5)

        print(f"Nod {i+1}: neutral")

        await furhat.request_face_headpose(
            yaw=0, pitch=0, roll=0,
            relative=True
        )
        await asyncio.sleep(1.0)

    print("Nodding test complete")




def _collect_features():
    """Every distinct parameter in EMOTES, with the strongest value used there."""
    best = {}
    for group in EMOTES.values():
        for steps in group.values():
            for params, _ in steps:
                for key, val in params.items():
                    if abs(val) > abs(best.get(key, 0)):
                        best[key] = val
    return best

async def test_features(path="feature_test.csv", hold=1.5, headpose=True):
    """Run in a cell: await test_features()
    Answer per item: y = works, n = nothing visible, s = weak/subtle, r = replay, or type a note."""
    await furhat.connect()
    await furhat.request_face_config(visibility=True, microexpressions=False)  # no built-in movement masking
    await furhat.request_face_reset()

    # print("test headpose")
    # await furhat.request_face_headpose(10,15,5, True)
    # await furhat.request_face_headpose(yaw=15, pitch=10, roll=0, relative=True)
    # await asyncio.sleep(20)

    items = []
    for key, val in sorted(_collect_features().items()):
        if key.startswith(("NECK_", "GAZE_")):
            items += [(key, abs(val)), (key, -abs(val))]
        else:
            items.append((key, min(1.0, abs(val))))
    if headpose:
        for axis in ("yaw", "pitch", "roll"):
            items += [(f"headpose:{axis}", 15), (f"headpose:{axis}", -15)]

    async def neutral():
        await head_home()
        await furhat.request_face_reset()
        
    async def show(key, val):
        err = ""
        try:
            if key.startswith("headpose:"):
                axis = key.split(":")[1]
                await head_move(**{axis: val})
            else:
                await furhat.request_face_params({key: val})
        except Exception as e:
            err = repr(e)
            print("  ERROR:", err)
        await asyncio.sleep(hold)
        await neutral()
        return err

    results = []
    try:
        for i, (key, val) in enumerate(items, 1):
            print(f"\n[{i}/{len(items)}] {key} = {val}")
            err = await show(key, val)
            answer = input("  Worked? [y / n / s / r = replay / note]: ").strip()
            while answer.lower() == "r":
                err = await show(key, val)
                answer = input("  Worked? [y / n / s / r = replay / note]: ").strip()
            results.append({"parameter": key, "value": val, "result": answer, "error": err})
            await asyncio.sleep(0.4)
    finally:
        try:
            await neutral()
            await furhat.request_face_config(microexpressions=True)
        except Exception:
            pass
        await furhat.disconnect()
        if results:
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=results[0].keys())
                w.writeheader()
                w.writerows(results)
            bad = [r for r in results if r["result"].lower() not in ("y", "yes")]
            print(f"\nSaved to {path}. Not clearly working ({len(bad)}):")
            for r in bad:
                print("  ", r["parameter"], r["value"], "->", r["result"] or "(blank)", r["error"])


if __name__ == "__main__":
    asyncio.run(main())
    
    # asyncio.run(test_all_emotes())
    # asyncio.run(test())
    # asyncio.run(test_nodding())  # emotes at low-confidence strength
    """Run in a cell: await test_features()
    Answer per item: y = works, n = nothing visible, s = weak/subtle, r = replay, or type a note."""

    # asyncio.run(test_features())
    pass


    