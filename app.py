"""NEXORA AI - Intelligent Personal Decision & Productivity Assistant (Flask + SQLite + Matplotlib)"""
import sqlite3, io, base64, os
from datetime import date, datetime, timedelta
from functools import wraps
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from flask import Flask, render_template, request, redirect, url_for, session, flash, g
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = "nexora-change-this-secret"
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nexora.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL, password TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL, category TEXT, importance INTEGER, effort REAL, due_date TEXT, status TEXT DEFAULT 'open', completed_at TEXT, FOREIGN KEY(user_id) REFERENCES users(id));
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, content TEXT NOT NULL, remind_at TEXT, FOREIGN KEY(user_id) REFERENCES users(id));
CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, day TEXT, activity TEXT, hours REAL, category TEXT, FOREIGN KEY(user_id) REFERENCES users(id));
"""

# ---------- database helpers ----------
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(e=None):
    d = g.pop("db", None)
    if d:
        d.close()

def init_db():
    con = sqlite3.connect(DB)
    con.executescript(SCHEMA)
    if not con.execute("SELECT 1 FROM users").fetchone():
        con.execute("INSERT INTO users(name,email,password) VALUES(?,?,?)",
                    ("Demo User", "demo@nexora.ai", generate_password_hash("demo123")))
        today = date.today()
        iso = lambda o: (today + timedelta(days=o)).isoformat()
        demo = [("Finish DBMS assignment", "Study", 5, 3, -1, "open"), ("Submit project report", "Project", 5, 4, 1, "open"),
                ("Gym session", "Health", 3, 1, 0, "done"), ("Revise Python notes", "Study", 4, 2, -3, "done"),
                ("Team meeting", "Work", 3, 1, -5, "done"), ("Pay electricity bill", "Personal", 2, .5, -2, "open"),
                ("Prepare presentation", "Project", 5, 5, 3, "open"), ("Read ML chapter", "Study", 3, 2, -8, "done"),
                ("Clean workspace", "Personal", 1, 1, -9, "open"), ("Mock test", "Study", 4, 2, -10, "done"),
                ("Buy groceries", "Personal", 2, 1, -4, "done"), ("Code review", "Work", 4, 2, -6, "done")]
        for t, c, i, e, off, st in demo:
            con.execute("INSERT INTO tasks(user_id,title,category,importance,effort,due_date,status,completed_at) VALUES(1,?,?,?,?,?,?,?)",
                        (t, c, i, e, iso(off), st, iso(off) + " 18:00" if st == "done" else None))
        for k, (a, h, c) in enumerate([("Coding", 3, "Study"), ("Gym", 1, "Health"), ("Project work", 4, "Project"),
                                       ("Reading", 2, "Study"), ("Social media", 2, "Leisure"), ("Coding", 3.5, "Study"), ("Meetings", 2, "Work")]):
            con.execute("INSERT INTO activity(user_id,day,activity,hours,category) VALUES(1,?,?,?,?)", (iso(k - 6), a, h, c))
        con.execute("INSERT INTO notes(user_id,content,remind_at) VALUES(1,'Submit mini project synopsis to guide',?)", (iso(1) + "T10:00",))
        con.execute("INSERT INTO notes(user_id,content,remind_at) VALUES(1,'Ideas: add voice input in future',NULL)")
    con.commit(); con.close()

# ---------- auth ----------
@app.before_request
def load_user():
    g.user = None
    if session.get("uid"):
        g.user = db().execute("SELECT * FROM users WHERE id=?", (session["uid"],)).fetchone()

def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if not g.user:
            flash("Please log in first.", "warning")
            return redirect(url_for("login"))
        return f(*a, **k)
    return w

# ---------- core algorithms ----------
def priority(t):
    """Smart priority = importance*3 + urgency*2 - effort*0.5. Urgency grows as the due date nears."""
    days = (date.fromisoformat(t["due_date"]) - date.today()).days
    urgency = 10 if days < 0 else max(0, 10 - days * 1.5)
    score = round(t["importance"] * 3 + urgency * 2 - t["effort"] * 0.5, 1)
    label = "High" if score >= 22 else "Medium" if score >= 12 else "Low"
    return {**dict(t), "score": score, "label": label, "days": days,
            "overdue": t["status"] == "open" and days < 0}

def user_tasks(uid):
    rows = db().execute("SELECT * FROM tasks WHERE user_id=?", (uid,)).fetchall()
    return sorted((priority(r) for r in rows), key=lambda x: -x["score"])

def productivity_score(uid, start, end):
    """60% completion rate + 40% on-time rate, for tasks due in [start, end]."""
    rows = db().execute("SELECT * FROM tasks WHERE user_id=? AND due_date BETWEEN ? AND ?",
                        (uid, start.isoformat(), end.isoformat())).fetchall()
    if not rows:
        return 0
    done = [r for r in rows if r["status"] == "done"]
    ontime = [r for r in done if (r["completed_at"] or "9")[:10] <= r["due_date"]]
    return round(100 * (0.6 * len(done) + 0.4 * len(ontime)) / len(rows))

def weekly_compare(uid):
    t = date.today()
    this_w = productivity_score(uid, t - timedelta(days=6), t)
    last_w = productivity_score(uid, t - timedelta(days=13), t - timedelta(days=7))
    return this_w, last_w, this_w - last_w

def suggestions(tasks, uid):
    """Personalised tips from completion history."""
    tips = []
    over = [t for t in tasks if t["overdue"]]
    if over:
        tips.append(f"You have {len(over)} overdue task(s). Start with '{over[0]['title']}' today.")
    cats = {}
    for t in tasks:
        c = cats.setdefault(t["category"], [0, 0]); c[1] += 1; c[0] += t["status"] == "done"
    weak = [(v[0] / v[1], k) for k, v in cats.items() if v[1] >= 2]
    if weak:
        r, k = min(weak)
        tips.append(f"Your weakest category is '{k}' ({round(r*100)}% completed). Break it into smaller tasks.")
    big = [t for t in tasks if t["status"] == "open" and t["effort"] >= 4]
    if big:
        tips.append(f"'{big[0]['title']}' needs {big[0]['effort']}h. Split it into 1-2 hour sessions.")
    days = {}
    for t in tasks:
        if t["completed_at"]:
            d = datetime.strptime(t["completed_at"][:10], "%Y-%m-%d").strftime("%A")
            days[d] = days.get(d, 0) + 1
    if days:
        tips.append(f"You complete the most tasks on {max(days, key=days.get)}. Schedule hard tasks then.")
    leisure = db().execute("SELECT SUM(hours) FROM activity WHERE user_id=? AND category='Leisure'", (uid,)).fetchone()[0] or 0
    if leisure > 10:
        tips.append("Leisure time is high this week. Try time-boxing it.")
    return tips or ["Add some tasks to receive personalised suggestions."]

def decision_rank(text):
    """Weighted decision matrix. Line 1: Criterion:weight,... ; next lines: Option: score,score,..."""
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    if len(lines) < 3:
        raise ValueError("Enter a criteria line and at least two option lines.")
    crit = []
    for p in lines[0].split(","):
        n, w = p.split(":")
        crit.append((n.strip(), float(w)))
    total_w = sum(w for _, w in crit)
    res = []
    for l in lines[1:]:
        name, sc = l.split(":")
        sc = [float(x) for x in sc.split(",")]
        if len(sc) != len(crit):
            raise ValueError(f"'{name}' needs {len(crit)} scores.")
        res.append((name.strip(), round(sum(s * w for s, (_, w) in zip(sc, crit)) / total_w, 2)))
    return crit, sorted(res, key=lambda x: -x[1])

# ---------- charts (Matplotlib -> base64 PNG) ----------
def fig_b64(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor=fig.get_facecolor(), dpi=110)
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()

def styled(kind, labels, values, title):
    fig, ax = plt.subplots(figsize=(5, 3), facecolor="#0f1224")
    ax.set_facecolor("#0f1224")
    cols = ["#7c5cff", "#00d4ff", "#ff5c8a", "#35e0a1", "#ffb84d", "#8b9bff"]
    if kind == "bar":
        ax.bar(labels, values, color="#7c5cff")
    elif kind == "line":
        ax.plot(labels, values, color="#00d4ff", marker="o", lw=2.5); ax.fill_between(labels, values, alpha=.15, color="#00d4ff")
    else:
        ax.pie(values, labels=labels, colors=cols, autopct="%1.0f%%", textprops={"color": "w", "fontsize": 8},
               wedgeprops={"width": .45, "edgecolor": "#0f1224"})
    ax.set_title(title, color="w", fontsize=11)
    if kind != "pie":
        ax.tick_params(colors="#9aa3c7", labelsize=8)
        for s in ax.spines.values(): s.set_color("#2a2f55")
    return fig_b64(fig)

def charts(uid):
    days = [date.today() - timedelta(days=i) for i in range(6, -1, -1)]
    lab = [d.strftime("%a") for d in days]
    q = db().execute
    done = [q("SELECT COUNT(*) FROM tasks WHERE user_id=? AND substr(completed_at,1,10)=?", (uid, d.isoformat())).fetchone()[0] for d in days]
    hrs = [q("SELECT COALESCE(SUM(hours),0) FROM activity WHERE user_id=? AND day=?", (uid, d.isoformat())).fetchone()[0] for d in days]
    cats = q("SELECT category, COUNT(*) c FROM tasks WHERE user_id=? GROUP BY category", (uid,)).fetchall()
    out = {"done": styled("bar", lab, done, "Tasks completed (7 days)"), "hours": styled("line", lab, hrs, "Activity hours (7 days)")}
    out["cats"] = styled("pie", [c[0] for c in cats], [c[1] for c in cats], "Tasks by category") if cats else None
    return out

# ---------- routes ----------
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        n, e, p = request.form["name"].strip(), request.form["email"].strip().lower(), request.form["password"]
        if not n or "@" not in e or len(p) < 6:
            flash("Enter a name, valid email and a password of 6+ characters.", "danger")
        else:
            try:
                db().execute("INSERT INTO users(name,email,password) VALUES(?,?,?)", (n, e, generate_password_hash(p)))
                db().commit()
                flash("Account created. Please log in.", "success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("That email is already registered.", "danger")
    return render_template("auth.html", mode="register")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = db().execute("SELECT * FROM users WHERE email=?", (request.form["email"].strip().lower(),)).fetchone()
        if u and check_password_hash(u["password"], request.form["password"]):
            session["uid"] = u["id"]
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "danger")
    return render_template("auth.html", mode="login")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))

@app.route("/dashboard")
@login_required
def dashboard():
    uid = g.user["id"]
    tasks = user_tasks(uid)
    openT = [t for t in tasks if t["status"] == "open"]
    this_w, last_w, diff = weekly_compare(uid)
    return render_template("dashboard.html", tasks=tasks, top=openT[:5], score=this_w, last=last_w, diff=diff,
                           pending=len(openT), overdue=sum(t["overdue"] for t in tasks),
                           done=len(tasks) - len(openT), tips=suggestions(tasks, uid), ch=charts(uid))

@app.route("/tasks", methods=["GET", "POST"])
@login_required
def tasks():
    if request.method == "POST":
        try:
            title = request.form["title"].strip()
            imp, eff = int(request.form["importance"]), float(request.form["effort"])
            due = date.fromisoformat(request.form["due_date"]).isoformat()
            if not title or not 1 <= imp <= 5 or eff <= 0:
                raise ValueError
            db().execute("INSERT INTO tasks(user_id,title,category,importance,effort,due_date) VALUES(?,?,?,?,?,?)",
                         (g.user["id"], title, request.form["category"], imp, eff, due))
            db().commit(); flash("Task added.", "success")
        except (ValueError, KeyError):
            flash("Invalid task data. Check title, importance (1-5), effort and date.", "danger")
        return redirect(url_for("tasks"))
    return render_template("tasks.html", tasks=user_tasks(g.user["id"]))

@app.route("/tasks/<int:tid>/<action>")
@login_required
def task_action(tid, action):
    if action == "done":
        db().execute("UPDATE tasks SET status='done', completed_at=? WHERE id=? AND user_id=?",
                     (datetime.now().strftime("%Y-%m-%d %H:%M"), tid, g.user["id"]))
    elif action == "delete":
        db().execute("DELETE FROM tasks WHERE id=? AND user_id=?", (tid, g.user["id"]))
    db().commit()
    return redirect(url_for("tasks"))

@app.route("/notes", methods=["GET", "POST"])
@login_required
def notes():
    if request.method == "POST":
        c = request.form["content"].strip()
        if c:
            db().execute("INSERT INTO notes(user_id,content,remind_at) VALUES(?,?,?)", (g.user["id"], c, request.form["remind_at"] or None))
            db().commit()
        return redirect(url_for("notes"))
    rows = db().execute("SELECT * FROM notes WHERE user_id=? ORDER BY id DESC", (g.user["id"],)).fetchall()
    return render_template("notes.html", notes=rows, now=datetime.now().strftime("%Y-%m-%dT%H:%M"))

@app.route("/notes/<int:nid>/delete")
@login_required
def note_delete(nid):
    db().execute("DELETE FROM notes WHERE id=? AND user_id=?", (nid, g.user["id"])); db().commit()
    return redirect(url_for("notes"))

@app.route("/activity", methods=["GET", "POST"])
@login_required
def activity():
    if request.method == "POST":
        try:
            h = float(request.form["hours"])
            if h <= 0 or h > 24 or not request.form["activity"].strip():
                raise ValueError
            db().execute("INSERT INTO activity(user_id,day,activity,hours,category) VALUES(?,?,?,?,?)",
                         (g.user["id"], request.form["day"], request.form["activity"].strip(), h, request.form["category"]))
            db().commit()
        except ValueError:
            flash("Hours must be between 0 and 24 and activity is required.", "danger")
        return redirect(url_for("activity"))
    rows = db().execute("SELECT * FROM activity WHERE user_id=? ORDER BY day DESC, id DESC LIMIT 30", (g.user["id"],)).fetchall()
    return render_template("activity.html", rows=rows, today=date.today().isoformat(), ch=charts(g.user["id"])["hours"])

@app.route("/decision", methods=["GET", "POST"])
@login_required
def decision():
    sample = "Salary:5, Growth:4, WorkLife:3\nOffer A: 8, 6, 5\nOffer B: 6, 9, 7\nOffer C: 7, 7, 9"
    text, result, crit = request.form.get("data", sample), None, None
    if request.method == "POST":
        try:
            crit, result = decision_rank(text)
        except (ValueError, ZeroDivisionError):
            flash("Format error. Follow the sample format exactly.", "danger")
    return render_template("decision.html", text=text, result=result, crit=crit)

@app.route("/report")
@login_required
def report():
    uid = g.user["id"]; t = date.today()
    this_w, last_w, diff = weekly_compare(uid)
    hrs = db().execute("SELECT COALESCE(SUM(hours),0) FROM activity WHERE user_id=? AND day>=?", (uid, (t - timedelta(days=6)).isoformat())).fetchone()[0]
    done = db().execute("SELECT COUNT(*) FROM tasks WHERE user_id=? AND substr(completed_at,1,10)>=?", (uid, (t - timedelta(days=6)).isoformat())).fetchone()[0]
    grade = "Excellent" if this_w >= 80 else "Good" if this_w >= 60 else "Needs improvement"
    return render_template("report.html", this_w=this_w, last_w=last_w, diff=diff, hrs=hrs, done=done, grade=grade,
                           tips=suggestions(user_tasks(uid), uid), ch=charts(uid), t=t)

@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        n, pw = request.form["name"].strip(), request.form["password"]
        if not n or (pw and len(pw) < 6):
            flash("Name required; new password needs 6+ characters.", "danger")
        else:
            db().execute("UPDATE users SET name=? WHERE id=?", (n, g.user["id"]))
            if pw:
                db().execute("UPDATE users SET password=? WHERE id=?", (generate_password_hash(pw), g.user["id"]))
            db().commit(); flash("Profile updated.", "success")
        return redirect(url_for("profile"))
    return render_template("profile.html")

if __name__ == "__main__":
    init_db()
    app.run(debug=True)
