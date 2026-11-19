from furhat_realtime_api import AsyncFurhatClient, Events
import asyncio
import csv
import re
import time
import tkinter as tk
from datetime import datetime
import ollama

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
 - Always respond in one or two short spoken sentences.
 - The use of markdown in your responses is strictly forbidden.
 - The use of Emojis in your responses is strictly forbidden.
 - Maintain a list of up to five plausible candidates.
 - Keep track of the confidence you have to make a solid guess in percentages.
 - Make a guess when you are over 90 percent confident that you have the answer.
 - Keep track of remaining guesses.
 - Maintain a list of topics, starting with: Celebrities, Fictional Characters, Animals, Objects. Remove topics that you have ruled out. 
 - Never invent answers that Player A has not provided.
 - If an answer is unclear, record it as Unknown.
 - If the user has confirmed that you guessed correctly, set game_over to true.
 - If you run out of guesses, set game_over to true.

SPEECH:
 - Always respond with one or two short spoken sentences.
 - The content field must contain only dialogue Furhat should speak.
 - Use natural conversational punctuation.
 - You may use ellipses (...) or em dashes (—) for suspense.
 - Never use markdown, emojis, SSML or XML tags.

OUTPUT:
 - Return ONLY a JSON object matching the supplied schema.
 - Always include every required field.
 - Do not put explanations outside the JSON object.
"""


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
    "end_speech_timeout": 1.0,
}

LED_LISTENING = "#00FF00"
LED_SPEAKING = "#FF0000"

GUESS_BUTTON_TEXT = "Guess incoming!"   # clicked when Furhat seems about to guess

FURHAT_BG, FURHAT_FG = "#E5E5EA", "#000000"
USER_BG, USER_FG = "#0B84FF", "#FFFFFF"
SYSTEM_FG = "#888888"
CHAT_BG = "#FFFFFF"

CONFIDENCE = 0

def confidence_tier(score):
    if score < 0.4:
        return "low"
    if score < 0.75:
        return "mid"
    return "high"


EMOTES = {
    "low": ["GazeAway", "BrowFrown", "ExpressFear", "Roll"],
    "mid": ["BrowRaise", "Nod", "Thoughtful"],
    "high": ["BigSmile", "Oh", "Smile"],
    # emote after wrong guesses
    "wrong": ["ExpressSad", "Shake", "Surprise"]
}

gesture_counter = {"low": 0, "mid": 0, "high": 0, "wrong": 0}


async def express_confidence():
    tier = confidence_tier(CONFIDENCE)
    options = EMOTES[tier]
    definition = options[gesture_counter[tier] % len(options)]   # rotate variants
    gesture_counter[tier] += 1
    ui.log_event("confidence", f"{CONFIDENCE:.2f} ({tier})")
    try:
        await furhat.request_gesture_start(name=definition, wait=False)
    except Exception as e:
        print("Gesture failed:", repr(e))

        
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

# ------------------------------------------------------------------ UI

ui = None


# ------------------------------------------------------------------ UI

from pydantic import BaseModel, Field
from typing import Literal


class QuestionAnswer(BaseModel):
    question: str
    answer: Literal["Yes", "No", "Unknown"]


class GameResponse(BaseModel):
    content: str = Field(
        description="Short, natural spoken response for Furhat. No markdown."
    )

    confidence: int = Field(
        ge=0,
        le=100,
        description="Confidence in the current best guess."
    )

    candidates: list[str] = Field(
        description="Up to five most likely candidates."
    )

    topics: list[Literal[
        "celebrity",
        "fictional_character",
        "animal",
        "object"
    ]]

    Q_A: list[QuestionAnswer] = Field(
        description="All questions asked so far and their answers."
    )

    guesses: list[str] = Field(
        description="All guesses made so far."
    )

    remaining_guesses: int = Field(
        ge=0,
        le=5
    )

    game_over: bool

# ------------------------------------------------------------------ UI



def plain(text):
    """Strip SSML tags and extra whitespace for display."""
    return " ".join(re.sub(r"<[^>]+>", " ", text).split())




from pydantic import BaseModel, Field
from typing import Literal


class QuestionAnswer(BaseModel):
    question: str
    answer: Literal["Yes", "No", "Unknown"]


class GameResponse(BaseModel):
    content: str = Field(
        description="Short, natural spoken response for Furhat. No markdown."
    )

    confidence: int = Field(
        ge=0,
        le=100,
        description="Confidence in the current best guess."
    )

    candidates: list[str] = Field(
        description="Up to five most likely candidates."
    )

    topics: list[Literal[
        "celebrity",
        "fictional_character",
        "animal",
        "object"
    ]]

    Q_A: list[QuestionAnswer] = Field(
        description="All questions asked so far and their answers."
    )

    guesses: list[str] = Field(
        description="All guesses made so far."
    )

    remaining_guesses: int = Field(
        ge=0,
        le=5
    )

    game_over: bool




# ------------------------------------------------------------------ 
# Ravi functions
async def set_led(color, label=""):
    await furhat.request_led_set(color)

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
    result = await furhat.send_event_and_wait(
        LISTEN_EVENT,
        return_type=[Events.response_hear_end, Events.response_listen_end],
        timeout=15.0,
    )
    if isinstance(result, dict):
        return result.get("text", "").strip()
    return ""


# ------------------------------------------------------------------ 
# game
async def game():
    await furhat.connect()
    await furhat.request_face_config(visibility=True, microexpressions=True)
    await furhat.request_gesture_start("BigSmile", wait=True)
    try:
        # greeting = """
        # <speak>
        #     Hi! Welcome to 'Who Am I with Furhat'.
        #     Take a celebrity, <prosody pitch="high">fictional character</prosody>, animal or object in mind and I will try to guess it.
        #     Let me know when you are ready to start!
        # </speak>
        # """

        greeting = """
                
                    Hi! Welcome to 'Who Am I with Furhat'.
                    Take a celebrity, fictional character, animal or object in mind and I will try to guess it.
                    Let me know when you are ready to start!
                
                """
        await furhat.request_voice_config(name="Danielle-Neural")
        print("Saying: ", greeting)
        await speak(greeting)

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
            
            print("\n--- GAME STATE ---")
            print(result.model_dump_json(indent=2))

            print("\nFurhat says:", result.content)
            params = {
                        "BROW_UP_LEFT": 0.8,
                        "BROW_UP_RIGHT": 0.8,
                        "SMILE_OPEN": 0.5,
                        "LOOK_LEFT": 0.3
                    }
            await furhat.request_face_params(params)

            await speak(result.content)
            # await asyncio.sleep(2)
            await furhat.request_face_reset()

            if result.game_over:
                await speak("That was fun! Thanks for playing.")
                break

            # async for sentence in ask_llm(heard):
            #     print("Saying:", sentence)
            #     # await express_confidence()     # starts the gesture, speech runs alongside
                
            #     await speak(sentence)
            #     params = {
            #                 "BROW_UP_LEFT": 0.8,
            #                 "BROW_UP_RIGHT": 0.8,
            #                 "SMILE_OPEN": 0.5,
            #                 "LOOK_LEFT": 0.3
            #             }
            #     await furhat.request_face_params(params)

            #     await asyncio.sleep(2)
            #     await furhat.request_face_reset()
    finally:
        try:
            await furhat.request_listen_stop()
        except Exception:
            pass
        await furhat.disconnect()
#correct

async def main():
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