import os
import sqlite3
from datetime import datetime
from flask import Flask, request, jsonify, send_file, session, redirect
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash

DB_PATH = os.path.join(os.path.dirname(__file__), 'prodmastery.db')

app = Flask(__name__)
app.secret_key = os.environ.get('APP_SECRET', 'change-this-secret')
login_manager = LoginManager(app)

# ---------------------------
# Database helpers
# ---------------------------
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            email TEXT UNIQUE,
            password_hash TEXT,
            created_at TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS mcq_questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            module TEXT,             -- 'pm24', 'agile', 'mixed'
            question TEXT,
            a TEXT, b TEXT, c TEXT, d TEXT,
            correct_index INTEGER,   -- 0..3
            explanation TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS quiz_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            module TEXT,
            score_pct INTEGER,
            correct INTEGER,
            wrong INTEGER,
            total INTEGER,
            created_at TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS trending (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            summary TEXT,
            url TEXT
        )
    """)
    conn.commit()
    seed_data(conn)
    conn.close()

def seed_data(conn):
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) as c FROM mcq_questions")
    count = cur.fetchone()["c"]
    if count >= 100:
        return
    topics_pm24 = [
        ("Product Discovery", "Validating ideas and user problems"),
        ("Design Thinking", "Empathize, Define, Ideate, Prototype, Test"),
        ("Roadmapping", "Now-Next-Later prioritization"),
        ("Lifecycle", "Intro, Growth, Maturity, Decline"),
        ("Metrics", "HEART, North Star metrics"),
        ("GTM Strategy", "Positioning and launch tactics"),
        ("User Research", "Surveys, interviews, ethnography"),
        ("PMF", "Product-Market Fit signals"),
        ("Pricing", "Value-based pricing"),
        ("Onboarding", "Activation and aha moments"),
    ]
    topics_agile = [
        ("Agile Principles", "Iterative delivery and customer collaboration"),
        ("Scrum", "Roles, ceremonies, artifacts"),
        ("Kanban", "Flow and WIP limits"),
        ("User Stories", "As a ... I want ... so that ..."),
        ("Backlog", "Refinement and prioritization"),
        ("Sprints", "Timeboxed iterations"),
        ("Retrospectives", "Inspect and adapt"),
        ("Velocity", "Throughput measurement"),
        ("Definition of Done", "Quality and completion criteria"),
        ("Agile Manifesto", "Values and principles"),
    ]
    def make_question(topic, module):
        t, hint = topic
        base_qs = [
            (f"What best describes {t}?", ["A fixed plan", "A learning-oriented process", "Purely engineering", "Marketing-only"], 1,
             f"{t} focuses on {hint}."),
            (f"Which is most important in {t}?", ["Output", "Customer value", "Code coverage", "Budget"], 1, "Customer value is central."),
            (f"In {t}, which statement is true?", ["Dates are rigid", "Continuous feedback matters", "Design is optional", "Research is waste"], 1,
             "Feedback loops are critical."),
            (f"What is a common pitfall in {t}?", ["Over-documentation", "User focus", "Testing", "Validation"], 0,
             "Excess process can hinder learning."),
            (f"Which practice supports {t}?", ["Ignoring data", "Pretotyping", "Skipping interviews", "Random prioritization"], 1,
             "Pretotyping validates demand quickly."),
        ]
        return [(module, q, opts[0], opts[1], opts[2], opts[3], ans, exp) for (q, opts, ans, exp) in base_qs]
    rows = []
    for topic in topics_pm24:
        rows += make_question(topic, "pm24")
    for topic in topics_agile:
        rows += make_question(topic, "agile")
    # Ensure at least 100 by duplicating mixed variants with small tweaks
    extra_needed = 100 - len(rows)
    base_mix = [
        ("Mixed Fundamentals", "Core concepts across PM and Agile"),
        ("Stakeholder Management", "Alignment and communication"),
        ("Prioritization", "Value/effort trade-offs"),
        ("Experimentation", "Rapid tests to reduce risk"),
        ("Ethics", "Responsible product decisions"),
    ]
    i = 0
    while extra_needed > 0:
        topic = base_mix[i % len(base_mix)]
        for (module, q, a, b, c, d, ans, exp) in make_question(topic, "mixed"):
            tweak = f" (v{(i % 5)+1})"
            rows.append(("mixed", q + tweak, a, b, c, d, ans, exp))
            extra_needed -= 1
            if extra_needed <= 0:
                break
        i += 1
    cur.executemany("""
        INSERT INTO mcq_questions (module, question, a, b, c, d, correct_index, explanation)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, rows)
    # Seed trending if empty
    cur.execute("SELECT COUNT(*) as c FROM trending")
    if cur.fetchone()["c"] == 0:
        trending_rows = [
            ("AI-assisted product discovery", "Using LLMs to synthesize insights and hypotheses", "https://martinfowler.com/articles/product-discovery.html"),
            ("Outcome-driven roadmaps", "Shift from features to measurable outcomes", "https://www.producttalk.org/"),
            ("North Star metrics", "Align teams around a single value metric", "https://amplitude.com/blog/north-star-metric"),
            ("Continuous discovery habits", "Weekly customer touchpoints to reduce risk", "https://www.producttalk.org/continuous-discovery-habits/"),
            ("Ethical product design", "Privacy, fairness, and responsible AI in products", "https://ethics.fast.ai/"),
        ]
        cur.executemany("INSERT INTO trending (title, summary, url) VALUES (?, ?, ?)", trending_rows)
    conn.commit()

# ---------------------------
# Auth model
# ---------------------------
class User(UserMixin):
    def __init__(self, id, name, email, password_hash):
        self.id = id
        self.name = name
        self.email = email
        self.password_hash = password_hash

@login_manager.user_loader
def load_user(user_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, name, email, password_hash FROM users WHERE id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    if row:
        return User(row["id"], row["name"], row["email"], row["password_hash"])
    return None

# ---------------------------
# Routes
# ---------------------------
@app.route("/")
def index():
    return send_file(os.path.join(os.path.dirname(__file__), "product-management-platform.html"))

@app.post("/api/register")
def api_register():
    data = request.get_json(force=True, silent=True) or {}
    name = data.get("name", "").strip()
    email = data.get("email", "").strip().lower()
    password = data.get("password", "")
    if not name or not email or not password or len(password) < 6:
        return jsonify({"ok": False, "error": "Invalid inputs"}), 400
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute(
            "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (name, email, generate_password_hash(password), datetime.utcnow().isoformat()),
        )
        conn.commit()
        user_id = cur.lastrowid
    except sqlite3.IntegrityError:
        conn.close()
        return jsonify({"ok": False, "error": "Email already registered"}), 400
    cur.execute("SELECT id, name, email, password_hash FROM users WHERE id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    user = User(row["id"], row["name"], row["email"], row["password_hash"])
    login_user(user)
    return jsonify({"ok": True, "user": {"name": user.name, "email": user.email}})

@app.post("/api/login")
def api_login():
    data = request.get_json(force=True, silent=True) or {}
    email = data.get("email", "").strip().lower()
    password = data.get("password", "")
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, name, email, password_hash FROM users WHERE email = ?", (email,))
    row = cur.fetchone()
    conn.close()
    if not row or not check_password_hash(row["password_hash"], password):
        return jsonify({"ok": False, "error": "Invalid email or password"}), 401
    user = User(row["id"], row["name"], row["email"], row["password_hash"])
    login_user(user)
    return jsonify({"ok": True, "user": {"name": user.name, "email": user.email}})

@app.get("/api/logout")
@login_required
def api_logout():
    logout_user()
    return jsonify({"ok": True})

@app.get("/api/mcq")
def api_mcq():
    module = request.args.get("module", "mixed")
    limit = int(request.args.get("limit", "25"))
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT id, module, question, a, b, c, d, correct_index, explanation
        FROM mcq_questions
        WHERE module = ?
        ORDER BY RANDOM()
        LIMIT ?
    """, (module, limit))
    rows = cur.fetchall()
    conn.close()
    qs = []
    for r in rows:
        qs.append({
            "id": r["id"],
            "cat": "PM 2.4" if module == "pm24" else ("Agile PM" if module == "agile" else "Mixed"),
            "q": r["question"],
            "opts": [r["a"], r["b"], r["c"], r["d"]],
            "ans": int(r["correct_index"]),
            "exp": r["explanation"],
        })
    return jsonify({"ok": True, "questions": qs})

@app.post("/api/history")
@login_required
def api_history_post():
    data = request.get_json(force=True, silent=True) or {}
    module = data.get("module", "mixed")
    correct = int(data.get("correct", 0))
    wrong = int(data.get("wrong", 0))
    total = int(data.get("total", correct + wrong))
    pct = int(data.get("pct", round((correct / max(total, 1)) * 100)))
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO quiz_history (user_id, module, score_pct, correct, wrong, total, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (current_user.id, module, pct, correct, wrong, total, datetime.utcnow().isoformat()))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})

@app.get("/api/history")
@login_required
def api_history_get():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT module, score_pct, correct, wrong, total, created_at
        FROM quiz_history
        WHERE user_id = ?
        ORDER BY created_at DESC
        LIMIT 100
    """, (current_user.id,))
    rows = cur.fetchall()
    conn.close()
    history = [{
        "date": r["created_at"],
        "type": "PM 2.4" if r["module"] == "pm24" else ("Agile PM" if r["module"] == "agile" else "Mixed"),
        "correct": r["correct"],
        "wrong": r["wrong"],
        "total": r["total"],
        "pct": r["score_pct"],
    } for r in rows]
    return jsonify({"ok": True, "history": history})

@app.get("/api/trending")
def api_trending():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT title, summary, url FROM trending ORDER BY id DESC LIMIT 8")
    rows = cur.fetchall()
    conn.close()
    return jsonify({"ok": True, "topics": [{"title": r["title"], "summary": r["summary"], "url": r["url"]} for r in rows]})

if __name__ == "__main__":
    init_db()
    app.run(host="127.0.0.1", port=5000, debug=True)
