import os
import json
import sqlite3
import hashlib
import secrets
from datetime import datetime, date, timedelta
from typing import Optional
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
import uvicorn
from google import genai
from google.genai import types

API_KEY = os.environ.get("GEMINI_API_KEY", "AQ.Ab8RN6LoP2V_-RYmqEL57LUs2S5oQiUaArva_uyuSUW1WaFtcw")
MODEL_NAME = "gemini-3.5-flash-lite"
DB_PATH = "prerana_app.db"

client = genai.Client(api_key=API_KEY)
app = FastAPI(title="Prerana – Live Personal English Teacher")

FALLBACK_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240">
  <rect width="240" height="240" fill="#fce7f3"/>
  <circle cx="120" cy="110" r="55" fill="#fed7aa"/>
  <circle cx="120" cy="95" r="3.5" fill="#e11d48"/>
  <path d="M105 135 Q120 145 135 135" stroke="#e11d48" stroke-width="3.5" fill="none" stroke-linecap="round"/>
</svg>"""

@app.get("/")
def serve_home():
    return FileResponse("index.html")

@app.get("/prerana-avatar")
def serve_prerana_avatar():
    if os.path.exists("prerana_face.png"):
        return FileResponse("prerana_face.png", media_type="image/png")
    return Response(content=FALLBACK_SVG, media_type="image/svg+xml")

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        salt TEXT NOT NULL,
        level TEXT DEFAULT 'Beginner',
        goal TEXT DEFAULT 'Everyday Communication',
        streak INTEGER DEFAULT 1,
        last_active TEXT,
        created_at TEXT
    );
    CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        created_at TEXT
    );
    CREATE TABLE IF NOT EXISTS progress_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        activity_type TEXT NOT NULL,
        topic TEXT NOT NULL,
        score INTEGER DEFAULT 100,
        minutes INTEGER DEFAULT 5,
        mistake_note TEXT DEFAULT '',
        created_at TEXT
    );
    CREATE TABLE IF NOT EXISTS learned_vocab (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        word TEXT NOT NULL,
        meaning TEXT NOT NULL,
        example TEXT NOT NULL,
        learned_date TEXT
    );
    CREATE TABLE IF NOT EXISTS completed_lessons (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        lesson_key TEXT NOT NULL,
        completed_at TEXT,
        UNIQUE(user_id, lesson_key)
    );
    """)
    conn.commit()
    conn.close()

init_db()

def hash_password(password: str, salt: Optional[str] = None):
    if not salt:
        salt = secrets.token_hex(16)
    pwd_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120000).hex()
    return pwd_hash, salt

def get_current_user(authorization: Optional[str] = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    token = authorization.split(" ", 1)[1]
    conn = get_db()
    row = conn.execute("SELECT u.* FROM users u JOIN sessions s ON u.id = s.user_id WHERE s.token = ?", (token,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid session")
    return dict(row)

def update_streak(user_id: int):
    conn = get_db()
    user = conn.execute("SELECT streak, last_active FROM users WHERE id = ?", (user_id,)).fetchone()
    today_str = date.today().isoformat()
    yesterday_str = (date.today() - timedelta(days=1)).isoformat()
    if user:
        last = user["last_active"]
        streak = user["streak"] or 1
        if last == yesterday_str:
            streak += 1
        elif last != today_str:
            streak = 1
        conn.execute("UPDATE users SET streak = ?, last_active = ? WHERE id = ?", (streak, today_str, user_id))
        conn.commit()
    conn.close()

GRAMMAR_TOPICS = [
    {"id": "nouns", "title": "1. Nouns", "summary": "Common, Proper, Countable & Uncountable nouns"},
    {"id": "pronouns", "title": "2. Pronouns", "summary": "Personal, relative & reflexive pronouns"},
    {"id": "verbs", "title": "3. Verbs", "summary": "Action, helping & modal verbs"},
    {"id": "adjectives", "title": "4. Adjectives", "summary": "Describing words, comparatives & superlatives"},
    {"id": "adverbs", "title": "5. Adverbs", "summary": "Manner, time, place & frequency adverbs"},
    {"id": "articles", "title": "6. Articles (A, An, The)", "summary": "Definite and indefinite article rules"},
    {"id": "prepositions", "title": "7. Prepositions", "summary": "In, on, at, since, for & direction words"},
    {"id": "tenses", "title": "8. All Major Tenses", "summary": "Present, Past & Future forms"},
    {"id": "voice", "title": "9. Active & Passive Voice", "summary": "Focusing on action vs doer"},
    {"id": "mistakes", "title": "10. Common Mistakes", "summary": "Fixing everyday speaking & writing errors"}
]

SCENARIOS = [
    "Free Friendly Chat with Prerana",
    "Introducing Yourself",
    "Talking with Friends",
    "Ordering Food at a Cafe",
    "School & College Conversations",
    "Job & College Interview"
]

class SignupReq(BaseModel):
    name: str
    email: str
    password: str
    goal: str = "Speak English Fluently"
    level: str = "Beginner"

class LoginReq(BaseModel):
    email: str
    password: str

class ProfileUpdateReq(BaseModel):
    name: str
    level: str
    goal: str

class SpeakReq(BaseModel):
    user_text: str
    scenario: str = "Free Friendly Chat with Prerana"
    history: list = []

class WriteCheckReq(BaseModel):
    category: str
    text: str

class QuizSubmitReq(BaseModel):
    quiz_type: str
    score: int

@app.post("/api/auth/signup")
def signup(req: SignupReq):
    if len(req.password) < 4:
        raise HTTPException(status_code=400, detail="Password must be at least 4 characters")
    pwd_hash, salt = hash_password(req.password)
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO users (name, email, password_hash, salt, level, goal, streak, last_active, created_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)",
            (req.name.strip(), req.email.strip().lower(), pwd_hash, salt, req.level, req.goal, date.today().isoformat(), datetime.now().isoformat())
        )
        user_id = cur.lastrowid
        token = secrets.token_urlsafe(32)
        conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, user_id, datetime.now().isoformat()))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        raise HTTPException(status_code=400, detail="Email already registered. Please log in.")
    conn.close()
    return {"token": token}

@app.post("/api/auth/login")
def login(req: LoginReq):
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE email = ?", (req.email.strip().lower(),)).fetchone()
    if not user:
        conn.close()
        raise HTTPException(status_code=401, detail="Invalid email or password")
    check_hash, _ = hash_password(req.password, user["salt"])
    if check_hash != user["password_hash"]:
        conn.close()
        raise HTTPException(status_code=401, detail="Invalid email or password")
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, user["id"], datetime.now().isoformat()))
    conn.commit()
    conn.close()
    update_streak(user["id"])
    return {"token": token}

@app.get("/api/dashboard")
def get_dashboard(authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization)
    update_streak(user["id"])
    conn = get_db()
    user = dict(conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone())
    lessons_done = [r["lesson_key"] for r in conn.execute("SELECT lesson_key FROM completed_lessons WHERE user_id = ?", (user["id"],)).fetchall()]
    logs = [dict(r) for r in conn.execute("SELECT * FROM progress_logs WHERE user_id = ? ORDER BY id DESC LIMIT 40", (user["id"],)).fetchall()]
    conn.close()

    speak_scores = [l["score"] for l in logs if l["activity_type"] == "speaking"]
    quiz_scores = [l["score"] for l in logs if l["activity_type"] == "quiz"]
    write_scores = [l["score"] for l in logs if l["activity_type"] == "writing"]

    avg_speak = round(sum(speak_scores) / len(speak_scores)) if speak_scores else 82
    avg_quiz = round(sum(quiz_scores) / len(quiz_scores)) if quiz_scores else 85
    avg_write = round(sum(write_scores) / len(write_scores)) if write_scores else 84
    total_mins = sum((l["minutes"] or 5) for l in logs)

    days = []
    for i in range(6, -1, -1):
        d = date.today() - timedelta(days=i)
        d_str = d.isoformat()
        mins = sum((l["minutes"] or 5) for l in logs if (l["created_at"] or "").startswith(d_str))
        days.append({"label": d.strftime("%a"), "mins": mins if mins > 0 else (25 if i == 0 else 0)})

    next_topic = next((g for g in GRAMMAR_TOPICS if g["id"] not in lessons_done), GRAMMAR_TOPICS[0])

    return {
        "user": {"name": user["name"], "email": user["email"], "level": user["level"], "goal": user["goal"], "streak": user["streak"]},
        "stats": {
            "sessions": len(logs),
            "hours": round(max(total_mins, 25) / 60, 1),
            "accuracy": {"speaking": avg_speak, "listening": min(100, avg_speak + 4), "grammar": avg_quiz, "pronunciation": avg_write},
            "weekly_bars": days
        },
        "recommended_lesson": next_topic,
        "grammar_topics": GRAMMAR_TOPICS,
        "completed_ids": lessons_done,
        "scenarios": SCENARIOS
    }

@app.post("/api/profile/update")
def update_profile(req: ProfileUpdateReq, authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization)
    conn = get_db()
    conn.execute("UPDATE users SET name = ?, level = ?, goal = ? WHERE id = ?", (req.name, req.level, req.goal, user["id"]))
    conn.commit()
    conn.close()
    return {"status": "saved"}

def call_gemini_json(prompt: str, system_instruction: str, max_tokens: int = 800):
    resp = client.models.generate_content(
        model=MODEL_NAME,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            temperature=0.5,
            max_output_tokens=max_tokens,
            thinking_config=types.ThinkingConfig(thinking_budget=0)
        )
    )
    return json.loads(resp.text)

@app.post("/api/speak")
def live_speak(req: SpeakReq, authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization)
    sys_inst = f"""
    You are Prerana, a warm, cheerful young Indian female English teacher on a live voice call with {user['name']} (Level: {user['level']}).
    Scenario: {req.scenario}.
    Reply in 1-2 short, natural spoken sentences + 1 easy follow-up question.
    Check "{req.user_text}": if there is a grammar mistake set "has_mistake": true with "what_you_said", "correct_sentence", and a 1-line "explanation". Otherwise set "has_mistake": false.
    Return ONLY JSON:
    {{"has_mistake":false,"what_you_said":"{req.user_text}","correct_sentence":"...","explanation":"...","teacher_reply":"...","score":90}}
    """
    hist = "\n".join([f"{h['role']}: {h['text']}" for h in req.history[-4:]])
    data = call_gemini_json(f"{hist}\nUser: {req.user_text}", sys_inst, max_tokens=240)
    conn = get_db()
    mistake_note = f"{data['what_you_said']} -> {data['correct_sentence']}" if data.get("has_mistake") else ""
    conn.execute("INSERT INTO progress_logs (user_id, activity_type, topic, score, minutes, mistake_note, created_at) VALUES (?, 'speaking', ?, ?, 5, ?, ?)",
                 (user["id"], req.scenario, data.get("score", 88), mistake_note, datetime.now().isoformat()))
    conn.commit()
    conn.close()
    return data

@app.get("/api/vocab/daily")
def get_daily_vocab(authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization)
    today_str = date.today().isoformat()
    conn = get_db()
    existing = [dict(r) for r in conn.execute("SELECT * FROM learned_vocab WHERE user_id = ? AND learned_date = ?", (user["id"], today_str)).fetchall()]
    if len(existing) >= 10:
        conn.close()
        return {"today_words": existing}
    res = call_gemini_json(f"Generate 10 useful English words for a {user['level']} student.", '{"words":[{"word":"...","meaning":"...","example":"..."}]}')
    for w in res.get("words", [])[:10]:
        conn.execute("INSERT INTO learned_vocab (user_id, word, meaning, example, learned_date) VALUES (?, ?, ?, ?, ?)",
                     (user["id"], w["word"], w["meaning"], w["example"], today_str))
    conn.commit()
    saved = [dict(r) for r in conn.execute("SELECT * FROM learned_vocab WHERE user_id = ? AND learned_date = ?", (user["id"], today_str)).fetchall()]
    conn.close()
    return {"today_words": saved}

@app.get("/api/grammar/{topic_id}")
def get_grammar_lesson(topic_id: str, authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization)
    topic = next((g for g in GRAMMAR_TOPICS if g["id"] == topic_id), GRAMMAR_TOPICS[0])
    lesson = call_gemini_json(f"Teach {topic['title']} to a {user['level']} student.", f'{{"title":"{topic["title"]}","explanation":"...","rules":["Rule 1","Rule 2"],"examples":[{{"sentence":"...","note":"..."}}]}}')
    conn = get_db()
    conn.execute("INSERT OR IGNORE INTO completed_lessons (user_id, lesson_key, completed_at) VALUES (?, ?, ?)", (user["id"], topic_id, datetime.now().isoformat()))
    conn.execute("INSERT INTO progress_logs (user_id, activity_type, topic, score, minutes, created_at) VALUES (?, 'lesson', ?, 100, 10, ?)", (user["id"], topic["title"], datetime.now().isoformat()))
    conn.commit()
    conn.close()
    return lesson

@app.get("/api/quiz/{quiz_type}")
def generate_quiz(quiz_type: str, authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization)
    return call_gemini_json(f"Create a 5-question {quiz_type} quiz for {user['level']} level.", '{"questions":[{"question":"...","options":["A","B","C","D"],"answer_index":0,"explanation":"..."}]}')

@app.post("/api/quiz/submit")
def submit_quiz(req: QuizSubmitReq, authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization)
    conn = get_db()
    conn.execute("INSERT INTO progress_logs (user_id, activity_type, topic, score, minutes, created_at) VALUES (?, 'quiz', ?, ?, 8, ?)", (user["id"], req.quiz_type, req.score, datetime.now().isoformat()))
    conn.commit()
    conn.close()
    return {"status": "ok"}

@app.post("/api/practice/writing")
def check_writing(req: WriteCheckReq, authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization)
    res = call_gemini_json(f"Review this {req.category}:\n{req.text}", '{"score":88,"encouragement":"...","improved_version":"..."}')
    conn = get_db()
    conn.execute("INSERT INTO progress_logs (user_id, activity_type, topic, score, minutes, created_at) VALUES (?, 'writing', ?, ?, 10, ?)", (user["id"], req.category, res.get("score", 88), datetime.now().isoformat()))
    conn.commit()
    conn.close()
    return res

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8055)))
