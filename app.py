from flask import Flask, render_template, request, redirect, session, flash, jsonify
import sqlite3
import os
import uuid
import requests
from datetime import datetime
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = "smart_notes_secret"

load_dotenv()
GROQ_API_KEY = os.getenv("GROQ_API_KEY")


def db():
    conn = sqlite3.connect("nikogda.db")
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = db()
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        avatar TEXT DEFAULT '',
        last_seen TEXT DEFAULT ''
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS workspaces(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        owner_id INTEGER NOT NULL,
        invite_code TEXT UNIQUE NOT NULL
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS workspace_members(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        workspace_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        role TEXT DEFAULT 'Member'
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS notes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        workspace_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS tasks(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        workspace_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        assigned_to INTEGER,
        title TEXT NOT NULL,
        description TEXT,
        deadline TEXT,
        priority TEXT DEFAULT 'Medium',
        status TEXT DEFAULT 'To Do',
        source TEXT DEFAULT 'manual',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS reminders(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        workspace_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        message TEXT,
        remind_at TEXT NOT NULL,
        is_done INTEGER DEFAULT 0
    )
    """)

    cursor.execute("""
    CREATE UNIQUE INDEX IF NOT EXISTS idx_workspace_member_unique
    ON workspace_members(workspace_id, user_id)
    """)

    conn.commit()
    conn.close()


init_db()


@app.before_request
def update_online_status():
    if "user_id" in session:
        conn = db()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE users SET last_seen=? WHERE id=?",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), session["user_id"])
        )
        conn.commit()
        conn.close()


def current_user():
    if "user_id" not in session:
        return None

    conn = db()
    user = conn.execute(
        "SELECT * FROM users WHERE id=?",
        (session["user_id"],)
    ).fetchone()
    conn.close()
    return user


def current_workspace_id():
    if "workspace_id" in session:
        return session["workspace_id"]

    if "user_id" not in session:
        return 0

    conn = db()
    cursor = conn.cursor()
    workspace = cursor.execute(
        """
        SELECT w.*
        FROM workspaces w
        JOIN workspace_members wm ON wm.workspace_id = w.id
        WHERE wm.user_id=?
        LIMIT 1
        """,
        (session["user_id"],)
    ).fetchone()

    if not workspace:
        invite_code = str(uuid.uuid4())[:8]
        cursor.execute(
            "INSERT INTO workspaces(name,owner_id,invite_code) VALUES(?,?,?)",
            ("Personal", session["user_id"], invite_code)
        )
        workspace_id = cursor.lastrowid
        cursor.execute(
            "INSERT INTO workspace_members(workspace_id,user_id,role) VALUES(?,?,?)",
            (workspace_id, session["user_id"], "Owner")
        )
        conn.commit()
    else:
        workspace_id = workspace["id"]

    conn.close()
    session["workspace_id"] = workspace_id
    return workspace_id


def is_workspace_member(workspace_id, user_id):
    conn = db()
    member = conn.execute(
        "SELECT * FROM workspace_members WHERE workspace_id=? AND user_id=?",
        (workspace_id, user_id)
    ).fetchone()
    conn.close()
    return member is not None


def get_ai_answer(system_prompt, user_prompt):
    if not GROQ_API_KEY:
        return "Groq API key is missing. Add GROQ_API_KEY to .env file."

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json"
    }

    payload = {
        "model": "llama-3.3-70b-versatile",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]
    }

    try:
        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=30
        )
        data = response.json()
        return data["choices"][0]["message"]["content"]
    except Exception as e:
        return str(e)


@app.route("/")
def login():
    return render_template("login.html")


@app.route("/register")
def register():
    return render_template("register.html")


@app.route("/register_user", methods=["POST"])
def register_user():
    name = request.form["name"]
    email = request.form["email"]
    password = request.form["password"]

    conn = db()
    cursor = conn.cursor()

    try:
        cursor.execute(
            "INSERT INTO users(name,email,password) VALUES(?,?,?)",
            (name, email, generate_password_hash(password))
        )
        user_id = cursor.lastrowid

        invite_code = str(uuid.uuid4())[:8]
        cursor.execute(
            "INSERT INTO workspaces(name,owner_id,invite_code) VALUES(?,?,?)",
            ("Personal", user_id, invite_code)
        )
        workspace_id = cursor.lastrowid

        cursor.execute(
            "INSERT INTO workspace_members(workspace_id,user_id,role) VALUES(?,?,?)",
            (workspace_id, user_id, "Owner")
        )

        conn.commit()
        conn.close()

        flash("Account created. Please login.")
        return redirect("/")
    except:
        conn.close()
        flash("User already exists.")
        return redirect("/register")


@app.route("/login_user", methods=["POST"])
def login_user():
    email = request.form["email"]
    password = request.form["password"]

    conn = db()
    user = conn.execute(
        "SELECT * FROM users WHERE email=?",
        (email,)
    ).fetchone()

    if user and check_password_hash(user["password"], password):
        workspace = conn.execute(
            """
            SELECT w.*
            FROM workspaces w
            JOIN workspace_members wm ON wm.workspace_id = w.id
            WHERE wm.user_id=?
            LIMIT 1
            """,
            (user["id"],)
        ).fetchone()

        session["user_id"] = user["id"]
        session["user"] = user["name"]

        if workspace:
            session["workspace_id"] = workspace["id"]

        conn.close()
        return redirect("/dashboard")

    conn.close()
    flash("Invalid login.")
    return redirect("/")


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect("/")

    workspace_id = current_workspace_id()
    conn = db()

    user = current_user()

    notes_count = conn.execute(
        "SELECT COUNT(*) FROM notes WHERE workspace_id=?",
        (workspace_id,)
    ).fetchone()[0]

    tasks_count = conn.execute(
        "SELECT COUNT(*) FROM tasks WHERE workspace_id=?",
        (workspace_id,)
    ).fetchone()[0]

    completed_count = conn.execute(
        "SELECT COUNT(*) FROM tasks WHERE workspace_id=? AND status='Completed'",
        (workspace_id,)
    ).fetchone()[0]

    active_tasks = conn.execute(
        """
        SELECT title, priority, status
        FROM tasks
        WHERE workspace_id=? AND status!='Completed'
        LIMIT 10
        """,
        (workspace_id,)
    ).fetchall()

    conn.close()

    tasks_text = ""
    for task in active_tasks:
        tasks_text += f"{task['title']} | {task['priority']} | {task['status']}\n"

    ai_recommendation = "Create tasks to get AI recommendations."

    if tasks_text:
        ai_recommendation = get_ai_answer(
            "You are SNMS AI productivity assistant. Give short practical recommendation.",
            tasks_text
        )

    return render_template(
        "dashboard.html",
        user=user,
        username=session["user"],
        notes_count=notes_count,
        tasks_count=tasks_count,
        completed_count=completed_count,
        ai_recommendation=ai_recommendation,
        ai_answer=""
    )


@app.route("/ai_chat", methods=["POST"])
def ai_chat():
    if "user_id" not in session:
        return redirect("/")

    question = request.form["question"]

    ai_answer = get_ai_answer(
        "You are SNMS AI Assistant. Help with notes, tasks, reminders, planning and diploma projects.",
        question
    )

    workspace_id = current_workspace_id()
    conn = db()

    user = current_user()

    notes_count = conn.execute(
        "SELECT COUNT(*) FROM notes WHERE workspace_id=?",
        (workspace_id,)
    ).fetchone()[0]

    tasks_count = conn.execute(
        "SELECT COUNT(*) FROM tasks WHERE workspace_id=?",
        (workspace_id,)
    ).fetchone()[0]

    completed_count = conn.execute(
        "SELECT COUNT(*) FROM tasks WHERE workspace_id=? AND status='Completed'",
        (workspace_id,)
    ).fetchone()[0]

    conn.close()

    return render_template(
        "dashboard.html",
        user=user,
        username=session["user"],
        notes_count=notes_count,
        tasks_count=tasks_count,
        completed_count=completed_count,
        ai_recommendation="",
        ai_answer=ai_answer
    )


@app.route("/notes")
def notes():
    if "user_id" not in session:
        return redirect("/")

    workspace_id = current_workspace_id()
    if not is_workspace_member(workspace_id, session["user_id"]):
        return redirect("/dashboard")

    conn = db()

    user = current_user()

    notes = conn.execute(
        """
        SELECT n.*, u.name AS author
        FROM notes n
        JOIN users u ON u.id = n.user_id
        WHERE n.workspace_id=?
        ORDER BY n.id DESC
        """,
        (workspace_id,)
    ).fetchall()

    conn.close()

    return render_template(
        "notes.html",
        user=user,
        username=session["user"],
        notes=notes,
        ai_summary=""
    )


@app.route("/add_note", methods=["POST"])
def add_note():
    if "user_id" not in session:
        return redirect("/")

    workspace_id = current_workspace_id()
    if not is_workspace_member(workspace_id, session["user_id"]):
        return redirect("/dashboard")

    title = request.form["title"]
    content = request.form["content"]

    conn = db()
    conn.execute(
        """
        INSERT INTO notes(workspace_id,user_id,title,content)
        VALUES(?,?,?,?)
        """,
        (workspace_id, session["user_id"], title, content)
    )
    conn.commit()
    conn.close()

    return redirect("/notes")


@app.route("/delete_note/<int:id>")
def delete_note(id):
    if "user_id" not in session:
        return redirect("/")

    workspace_id = current_workspace_id()
    if not is_workspace_member(workspace_id, session["user_id"]):
        return redirect("/dashboard")

    conn = db()
    conn.execute(
        "DELETE FROM notes WHERE id=? AND workspace_id=?",
        (id, workspace_id)
    )
    conn.commit()
    conn.close()

    return redirect("/notes")


@app.route("/edit_note/<int:id>", methods=["GET", "POST"])
def edit_note(id):
    if "user_id" not in session:
        return redirect("/")

    workspace_id = current_workspace_id()
    if not is_workspace_member(workspace_id, session["user_id"]):
        return redirect("/dashboard")

    conn = db()

    if request.method == "POST":
        conn.execute(
            """
            UPDATE notes
            SET title=?, content=?
            WHERE id=? AND workspace_id=?
            """,
            (
                request.form["title"],
                request.form["content"],
                id,
                workspace_id
            )
        )
        conn.commit()
        conn.close()
        return redirect("/notes")

    note = conn.execute(
        "SELECT * FROM notes WHERE id=? AND workspace_id=?",
        (id, workspace_id)
    ).fetchone()

    user = current_user()
    conn.close()

    return render_template(
        "edit_note.html",
        note=note,
        user=user,
        username=session["user"]
    )


@app.route("/ai_summary_note/<int:id>")
def ai_summary_note(id):
    if "user_id" not in session:
        return redirect("/")

    workspace_id = current_workspace_id()
    if not is_workspace_member(workspace_id, session["user_id"]):
        return redirect("/dashboard")

    conn = db()
    user = current_user()

    note = conn.execute(
        "SELECT * FROM notes WHERE id=? AND workspace_id=?",
        (id, workspace_id)
    ).fetchone()

    notes = conn.execute(
        """
        SELECT n.*, u.name AS author
        FROM notes n
        JOIN users u ON u.id = n.user_id
        WHERE n.workspace_id=?
        ORDER BY n.id DESC
        """,
        (workspace_id,)
    ).fetchall()

    conn.close()

    if not note:
        return redirect("/notes")

    ai_summary = get_ai_answer(
        "Analyze note. Return Short Summary, Key Points, Recommended Actions.",
        note["content"]
    )

    return render_template(
        "notes.html",
        user=user,
        username=session["user"],
        notes=notes,
        ai_summary=ai_summary
    )


@app.route("/create_tasks_from_note/<int:id>")
def create_tasks_from_note(id):
    if "user_id" not in session:
        return redirect("/")

    workspace_id = current_workspace_id()
    if not is_workspace_member(workspace_id, session["user_id"]):
        return redirect("/dashboard")

    conn = db()
    cursor = conn.cursor()

    note = cursor.execute(
        "SELECT * FROM notes WHERE id=? AND workspace_id=?",
        (id, workspace_id)
    ).fetchone()

    if not note:
        conn.close()
        return redirect("/notes")

    result = get_ai_answer(
        "Convert this note into tasks. Return one task per line. No numbering.",
        note["content"]
    )

    for line in result.split("\n"):
        title = line.strip().replace("-", "").strip()
        if title:
            cursor.execute(
                """
                INSERT INTO tasks(workspace_id,user_id,title,description,priority,status,source)
                VALUES(?,?,?,?,?,?,?)
                """,
                (
                    workspace_id,
                    session["user_id"],
                    title,
                    "Generated from note by AI",
                    "Medium",
                    "To Do",
                    "AI"
                )
            )

    conn.commit()
    conn.close()

    return redirect("/tasks")


@app.route("/tasks")
def tasks():
    if "user_id" not in session:
        return redirect("/")

    conn = db()
    user = current_user()

    tasks = conn.execute(
        """
        SELECT t.*, u.name AS creator
        FROM tasks t
        JOIN users u ON u.id = t.user_id
        WHERE t.workspace_id=?
        ORDER BY t.id DESC
        """,
        (current_workspace_id(),)
    ).fetchall()

    conn.close()

    return render_template(
        "tasks.html",
        user=user,
        username=session["user"],
        tasks=tasks,
        plan="",
        breakdown=""
    )


@app.route("/add_task", methods=["POST"])
def add_task():
    if "user_id" not in session:
        return redirect("/")

    conn = db()
    conn.execute(
        """
        INSERT INTO tasks(workspace_id,user_id,title,description,deadline,priority,status,source)
        VALUES(?,?,?,?,?,?,?,?)
        """,
        (
            current_workspace_id(),
            session["user_id"],
            request.form["title"],
            request.form["description"],
            request.form["deadline"],
            request.form["priority"],
            "To Do",
            "manual"
        )
    )
    conn.commit()
    conn.close()

    return redirect("/tasks")


@app.route("/edit_task/<int:id>", methods=["GET", "POST"])
def edit_task(id):
    if "user_id" not in session:
        return redirect("/")

    conn = db()
    task = conn.execute(
        "SELECT * FROM tasks WHERE id=? AND workspace_id=?",
        (id, current_workspace_id())
    ).fetchone()

    if not task:
        conn.close()
        return redirect("/tasks")

    if request.method == "POST":
        conn.execute(
            """
            UPDATE tasks
            SET title=?, description=?, deadline=?, priority=?, status=?
            WHERE id=? AND workspace_id=?
            """,
            (
                request.form["title"],
                request.form["description"],
                request.form["deadline"],
                request.form["priority"],
                request.form["status"],
                id,
                current_workspace_id()
            )
        )
        conn.commit()
        conn.close()
        return redirect("/tasks")

    user = current_user()
    conn.close()

    return render_template(
        "edit_task.html",
        task=task,
        user=user,
        username=session["user"]
    )


@app.route("/start_task/<int:id>")
def start_task(id):
    if "user_id" not in session:
        return redirect("/")

    conn = db()
    conn.execute(
        "UPDATE tasks SET status='In Progress' WHERE id=? AND workspace_id=?",
        (id, current_workspace_id())
    )
    conn.commit()
    conn.close()

    return redirect("/tasks")


@app.route("/complete_task/<int:id>")
def complete_task(id):
    if "user_id" not in session:
        return redirect("/")

    conn = db()
    conn.execute(
        "UPDATE tasks SET status='Completed' WHERE id=? AND workspace_id=?",
        (id, current_workspace_id())
    )
    conn.commit()
    conn.close()

    return redirect("/tasks")


@app.route("/delete_task/<int:id>")
def delete_task(id):
    if "user_id" not in session:
        return redirect("/")

    conn = db()
    conn.execute(
        "DELETE FROM tasks WHERE id=? AND workspace_id=?",
        (id, current_workspace_id())
    )
    conn.commit()
    conn.close()

    return redirect("/tasks")


@app.route("/task_breakdown/<int:id>")
def task_breakdown(id):
    if "user_id" not in session:
        return redirect("/")

    conn = db()
    user = current_user()

    task = conn.execute(
        "SELECT * FROM tasks WHERE id=? AND workspace_id=?",
        (id, current_workspace_id())
    ).fetchone()

    tasks = conn.execute(
        """
        SELECT t.*, u.name AS creator
        FROM tasks t
        JOIN users u ON u.id = t.user_id
        WHERE t.workspace_id=?
        ORDER BY t.id DESC
        """,
        (current_workspace_id(),)
    ).fetchall()

    conn.close()

    breakdown = ""

    if task:
        breakdown = get_ai_answer(
            "Break this task into clear small steps.",
            task["title"]
        )

    return render_template(
        "tasks.html",
        user=user,
        username=session["user"],
        tasks=tasks,
        plan="",
        breakdown=breakdown
    )


@app.route("/generate_plan", methods=["POST"])
def generate_plan():
    if "user_id" not in session:
        return redirect("/")

    conn = db()
    user = current_user()

    tasks_for_ai = conn.execute(
        """
        SELECT title, priority, status
        FROM tasks
        WHERE workspace_id=? AND status!='Completed'
        """,
        (current_workspace_id(),)
    ).fetchall()

    tasks = conn.execute(
        """
        SELECT t.*, u.name AS creator
        FROM tasks t
        JOIN users u ON u.id = t.user_id
        WHERE t.workspace_id=?
        ORDER BY t.id DESC
        """,
        (current_workspace_id(),)
    ).fetchall()

    conn.close()

    tasks_text = ""
    for task in tasks_for_ai:
        tasks_text += f"{task['title']} | {task['priority']} | {task['status']}\n"

    plan = get_ai_answer(
        "Create a weekly productivity plan from these tasks.",
        tasks_text
    )

    return render_template(
        "tasks.html",
        user=user,
        username=session["user"],
        tasks=tasks,
        plan=plan,
        breakdown=""
    )


@app.route("/reminders")
def reminders():
    if "user_id" not in session:
        return redirect("/")

    conn = db()
    user = current_user()

    reminders = conn.execute(
        """
        SELECT *
        FROM reminders
        WHERE workspace_id=?
        ORDER BY remind_at ASC
        """,
        (current_workspace_id(),)
    ).fetchall()

    conn.close()

    return render_template(
        "reminders.html",
        user=user,
        username=session["user"],
        reminders=reminders
    )


@app.route("/add_reminder", methods=["POST"])
def add_reminder():
    if "user_id" not in session:
        return redirect("/")

    conn = db()
    conn.execute(
        """
        INSERT INTO reminders(workspace_id,user_id,title,message,remind_at)
        VALUES(?,?,?,?,?)
        """,
        (
            current_workspace_id(),
            session["user_id"],
            request.form["title"],
            request.form["message"],
            request.form["remind_at"]
        )
    )
    conn.commit()
    conn.close()

    return redirect("/reminders")


@app.route("/delete_reminder/<int:id>")
def delete_reminder(id):
    if "user_id" not in session:
        return redirect("/")

    conn = db()
    conn.execute(
        "DELETE FROM reminders WHERE id=? AND workspace_id=?",
        (id, current_workspace_id())
    )
    conn.commit()
    conn.close()

    return redirect("/reminders")


@app.route("/api/reminders_due")
def reminders_due():
    if "user_id" not in session:
        return jsonify([])

    now = datetime.now().strftime("%Y-%m-%dT%H:%M")

    conn = db()
    reminders = conn.execute(
        """
        SELECT *
        FROM reminders
        WHERE workspace_id=?
        AND is_done=0
        AND remind_at<=?
        """,
        (current_workspace_id(), now)
    ).fetchall()

    result = []

    for reminder in reminders:
        result.append({
            "id": reminder["id"],
            "title": reminder["title"],
            "message": reminder["message"]
        })

        conn.execute(
            "UPDATE reminders SET is_done=1 WHERE id=?",
            (reminder["id"],)
        )

    conn.commit()
    conn.close()

    return jsonify(result)


@app.route("/settings")
def settings():
    if "user_id" not in session:
        return redirect("/")

    user = current_user()

    return render_template(
        "settings.html",
        user=user,
        username=session["user"]
    )


@app.route("/update_profile", methods=["POST"])
def update_profile():
    if "user_id" not in session:
        return redirect("/")

    name = request.form["name"]
    avatar = request.files.get("avatar")
    avatar_path = current_user()["avatar"]

    if avatar and avatar.filename:
        folder = "static/uploads"

        if not os.path.exists(folder):
            os.makedirs(folder)

        filename = secure_filename(avatar.filename)
        path = os.path.join(folder, filename)
        avatar.save(path)
        avatar_path = "/static/uploads/" + filename

    conn = db()
    conn.execute(
        "UPDATE users SET name=?, avatar=? WHERE id=?",
        (name, avatar_path, session["user_id"])
    )
    conn.commit()
    conn.close()

    session["user"] = name

    return redirect("/settings")


@app.route("/change_password", methods=["POST"])
def change_password():
    if "user_id" not in session:
        return redirect("/")

    old_password = request.form["old_password"]
    new_password = request.form["new_password"]

    user = current_user()

    if not check_password_hash(user["password"], old_password):
        flash("Wrong current password.")
        return redirect("/settings")

    conn = db()
    conn.execute(
        "UPDATE users SET password=? WHERE id=?",
        (generate_password_hash(new_password), session["user_id"])
    )
    conn.commit()
    conn.close()

    flash("Password changed.")
    return redirect("/settings")


if __name__ == "__main__":
    app.run(debug=False, use_reloader=False)
