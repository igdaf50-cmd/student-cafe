import hashlib
import os
from pathlib import Path
import sqlite3
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "cafe.db"

st.set_page_config(page_title="Student Cafe", layout="wide")

CUR = "₹"
WARN = 0.8
PARENT_MAX = 5000
ADMIN_MAX = 100000

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        full_name TEXT NOT NULL,
        role TEXT NOT NULL,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT DEFAULT (datetime('now', 'localtime'))
    )""",
    """CREATE TABLE IF NOT EXISTS parents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER UNIQUE NOT NULL,
        phone TEXT,
        FOREIGN KEY (user_id) REFERENCES users(id)
    )""",
    """CREATE TABLE IF NOT EXISTS students (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER UNIQUE NOT NULL,
        parent_id INTEGER NOT NULL,
        student_code TEXT UNIQUE NOT NULL,
        credit_limit REAL NOT NULL DEFAULT 500,
        current_due REAL NOT NULL DEFAULT 0,
        FOREIGN KEY (user_id) REFERENCES users(id),
        FOREIGN KEY (parent_id) REFERENCES parents(id)
    )""",
    """CREATE TABLE IF NOT EXISTS menu_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        category TEXT NOT NULL,
        price REAL NOT NULL,
        is_available INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NULL,
        staff_id INTEGER NOT NULL,
        payment_method TEXT NOT NULL,
        total REAL NOT NULL,
        created_at TEXT DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (student_id) REFERENCES students(id),
        FOREIGN KEY (staff_id) REFERENCES users(id)
    )""",
    """CREATE TABLE IF NOT EXISTS order_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL,
        item_name TEXT NOT NULL,
        unit_price REAL NOT NULL,
        quantity INTEGER NOT NULL,
        FOREIGN KEY (order_id) REFERENCES orders(id)
    )""",
]

MENU = [
    ("Masala Dosa", "Meals", 45),
    ("Veg Biryani", "Meals", 80),
    ("Fried Rice", "Meals", 70),
    ("Veg Sandwich", "Snacks", 35),
    ("Samosa", "Snacks", 15),
    ("Tea", "Beverages", 10),
    ("Coffee", "Beverages", 20),
    ("Cold Coffee", "Beverages", 40),
    ("Brownie", "Desserts", 50),
]


def _open_conn():
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def db():
    conn = st.session_state.get("conn")
    if conn is None:
        conn = _open_conn()
        st.session_state["conn"] = conn
    else:
        try:
            conn.execute("SELECT 1")
        except sqlite3.Error:
            conn = _open_conn()
            st.session_state["conn"] = conn
    return conn


def select(sql, args=(), one=False):
    cur = db().cursor()
    try:
        cur.execute(sql, args)
        rows = [dict(r) for r in cur.fetchall()]
        if one:
            return rows[0] if rows else None
        return rows
    finally:
        cur.close()


def run(sql, args=()):
    conn = db()
    cur = conn.cursor()
    try:
        cur.execute(sql, args)
        conn.commit()
        return cur.lastrowid
    finally:
        cur.close()


def transact(work):
    conn = db()
    cur = conn.cursor()
    try:
        conn.execute("BEGIN IMMEDIATE")
        result = work(cur)
        conn.commit()
        return result
    except BaseException:
        conn.rollback()
        raise
    finally:
        cur.close()


@st.cache_resource
def setup():
    conn = _open_conn()
    cur = conn.cursor()
    try:
        for sql in SCHEMA:
            cur.execute(sql)
        conn.commit()
        cur.execute("SELECT COUNT(*) AS c FROM users")
        fresh = cur.fetchone()["c"] == 0
    finally:
        cur.close()
        conn.close()

    if fresh:
        add_user("admin", "Café Administrator", "admin123", "admin")
        add_user("staff", "Staff", "staff123", "staff")
        add_user("parent", "Parent", "parent123", "parent")
        pid = select("SELECT id FROM parents LIMIT 1", one=True)["id"]
        add_user("S01", "KID1", "student123", "student", "STU-1001", 500, pid)
        add_user("S02", "KID2", "student123", "student", "STU-1002", 400, pid)
        add_user("S03", "KID3", "student123", "student", "STU-1003", 300, pid)

        for item in MENU:
            run("INSERT INTO menu_items (name, category, price) VALUES (?, ?, ?)", item)

    return True


def hash_pw(password, salt=None):
    salt = salt or os.urandom(16).hex()
    digest = hashlib.scrypt(password.encode(), salt=salt.encode(), n=2**14, r=8, p=1, maxmem=2**26).hex()
    return salt + "$" + digest


def verify(password, stored):
    parts = stored.split("$", 1)
    if len(parts) != 2:
        return False
    return hashlib.compare_digest(hash_pw(password, parts[0]), stored)


def money(x):
    return f"{CUR}{float(x):,.2f}"


def usage(s):
    cd = s["current_due"]
    cl = s["credit_limit"]
    if cd <= 0:
        return 0.0
    if cl > 0:
        return float(cd / cl)
    return 1.0


def check(s, total):
    new_due = s["current_due"] + total
    if new_due > s["credit_limit"]:
        left = max(s["credit_limit"] - s["current_due"], 0)
        return False, f"Blocked: {money(total)} is more than the available credit ({money(left)})."
    if s["credit_limit"] > 0 and (new_due / s["credit_limit"]) >= WARN:
        return True, f"Warning: this brings credit usage to {float(new_due / s['credit_limit']):.0%}."
    return True, ""


def add_user(username, name, password, role, code="", limit=500, parent_id=None, phone=""):
    username = username.strip().lower()
    valid_chars = username.replace("_", "").replace(".", "").isalnum()
    if len(username) < 3 or len(username) > 50 or not valid_chars:
        raise ValueError("Username: 3-50 letters or numbers (dot and underscore allowed).")
    if not name.strip():
        raise ValueError("Enter the full name.")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    if role == "student" and not code.strip():
        raise ValueError("Students need a student ID.")

    def work(cur):
        cur.execute(
            "INSERT INTO users (username, password_hash, full_name, role) VALUES (?, ?, ?, ?)",
            (username, hash_pw(password), name.strip(), role),
        )
        uid = cur.lastrowid
        if role == "student":
            cur.execute(
                "INSERT INTO students (user_id, parent_id, student_code, credit_limit) VALUES (?, ?, ?, ?)",
                (uid, parent_id, code.strip().upper(), limit),
            )
        elif role == "parent":
            cur.execute("INSERT INTO parents (user_id, phone) VALUES (?, ?)", (uid, phone or None))

    try:
        transact(work)
    except sqlite3.IntegrityError:
        raise ValueError("That username or student ID already exists.")


def place_order(user, cart, method, student_id):
    if user["role"] not in ("staff", "admin"):
        raise PermissionError("You can't create orders.")
    if not cart:
        raise ValueError("Add at least one item to the order.")

    def work(cur):
        placeholders = ", ".join(["?"] * len(cart))
        sql = f"SELECT id, name, price FROM menu_items WHERE is_available = 1 AND id IN ({placeholders})"
        cur.execute(sql, list(cart.keys()))
        items = {row["id"]: dict(row) for row in cur.fetchall()}

        if len(items) != len(cart):
            raise ValueError("One of the items is unavailable. Refresh the menu and try again.")

        total = sum(items[item_id]["price"] * qty for item_id, qty in cart.items())

        student = None
        new_due = None
        if student_id:
            cur.execute(
                "SELECT s.*, u.is_active FROM students s JOIN users u ON u.id = s.user_id WHERE s.id = ?",
                (student_id,),
            )
            row = cur.fetchone()
            student = dict(row) if row else None
            if not student or not student["is_active"]:
                raise ValueError("Student account not found or inactive.")

        if method == "credit":
            if not student:
                raise ValueError("Select a student for credit orders.")
            allowed, message = check(student, total)
            if not allowed:
                raise ValueError(message)
            new_due = student["current_due"] + total

        cur.execute(
            "INSERT INTO orders (student_id, staff_id, payment_method, total) VALUES (?, ?, ?, ?)",
            (student_id, user["id"], method, total),
        )
        order_id = cur.lastrowid

        for item_id, qty in cart.items():
            menu_row = items[item_id]
            cur.execute(
                "INSERT INTO order_items (order_id, item_name, unit_price, quantity) VALUES (?, ?, ?, ?)",
                (order_id, menu_row["name"], menu_row["price"], qty),
            )

        if new_due is not None:
            cur.execute("UPDATE students SET current_due = ? WHERE id = ?", (new_due, student_id))

        return order_id, total, new_due

    return transact(work)


def set_limit(user, student_id, new_limit):
    student = select(
        "SELECT s.*, p.user_id AS parent_user FROM students s LEFT JOIN parents p ON p.id = s.parent_id WHERE s.id = ?",
        (student_id,),
        one=True,
    )
    if not student:
        raise ValueError("Student not found.")

    if user["role"] == "parent":
        if student["parent_user"] != user["id"]:
            raise PermissionError("You can only change limits for your own linked student.")
        if new_limit > PARENT_MAX:
            raise ValueError(f"Parent cap is {money(PARENT_MAX)}. Contact an admin for a higher limit.")
        if new_limit < student["current_due"]:
            raise ValueError(f"Limit cannot be lower than current due ({money(student['current_due'])}).")
    elif user["role"] == "admin":
        if new_limit > ADMIN_MAX:
            raise ValueError(f"Admin cap is {money(ADMIN_MAX)}.")
    else:
        raise PermissionError("You do not have permission to change credit limits.")

    run("UPDATE students SET credit_limit = ? WHERE id = ?", (new_limit, student_id))


def flash(text, warn=False):
    st.session_state["msg"] = (text, warn)


def show(rows, money_cols=()):
    if not rows:
        st.info("Nothing to show yet.")
        return
    formatted_rows = [
        {col: (money(val) if col in money_cols else val) for col, val in row.items()}
        for row in rows
    ]
    st.dataframe(formatted_rows, hide_index=True)


def credit_view(s, who="You have"):
    u = usage(s)
    cols = st.columns(4)
    cols[0].metric("Credit limit", money(s["credit_limit"]))
    cols[1].metric("Current due", money(s["current_due"]))
    cols[2].metric("Available", money(max(s["credit_limit"] - s["current_due"], 0)))
    cols[3].metric("Used", f"{u:.0%}")
    st.progress(min(u, 1.0))
    if u >= 1:
        st.error(f"{who} reached the credit limit. New credit purchases are blocked.")
    elif u >= WARN:
        st.warning(f"{who} used {u:.0%} of the credit limit.")


def history(student_id):
    st.subheader("Purchases")
    show(
        select(
            "SELECT o.id AS 'Order', o.created_at AS 'When', "
            "GROUP_CONCAT(i.quantity || '× ' || i.item_name, ', ') AS 'Items', "
            "o.payment_method AS 'Paid with', o.total AS 'Total' "
            "FROM orders o JOIN order_items i ON i.order_id = o.id "
            "WHERE o.student_id = ? GROUP BY o.id, o.created_at, o.payment_method, o.total "
            "ORDER BY o.created_at DESC LIMIT 100",
            (student_id,),
        ),
        ["Total"],
    )


def pick_student(key, walk_in=False):
    text = st.text_input("Find a student", key=f"{key}_q", placeholder="Name, student ID or username")
    like = f"%{text.strip()}%"
    rows = select(
        "SELECT s.*, u.full_name FROM students s JOIN users u ON u.id = s.user_id "
        "WHERE u.is_active = 1 AND (u.full_name LIKE ? OR u.username LIKE ? OR s.student_code LIKE ?) "
        "ORDER BY u.full_name LIMIT 25",
        (like, like, like),
    )
    by_id = {r["id"]: r for r in rows}
    options = ([None] if walk_in else []) + list(by_id)
    if not options:
        st.info("No matching students.")
        return None

    def format_student_option(student_id):
        if student_id is None:
            return "Walk-in customer (cash only)"
        student = by_id.get(student_id)
        if not student:
            return "Select a student"
        return f"{student['full_name']} · {student['student_code']} · due {money(student['current_due'])}"

    pick = st.selectbox("Student", options, key=f"{key}_sel", format_func=format_student_option)
    return by_id.get(pick)


def student_page(user):
    s = select("SELECT * FROM students WHERE user_id = ?", (user["id"],), one=True)
    st.title(f"Hello, {user['full_name'].split()[0]}")
    if not s:
        st.warning("No student profile is linked to this login. Ask the café admin.")
        return
    st.caption(f"Student ID {s['student_code']}")
    credit_view(s)
    history(s["id"])


def parent_page(user):
    st.title(f"Hello, {user['full_name'].split()[0]}")
    kids = select(
        "SELECT s.*, u.full_name FROM students s "
        "JOIN parents p ON p.id = s.parent_id JOIN users u ON u.id = s.user_id "
        "WHERE p.user_id = ? ORDER BY u.full_name",
        (user["id"],),
    )
    if not kids:
        st.info("No students are linked to your account yet. Ask the café admin to link your child.")
        return

    by_id = {child["id"]: child for child in kids}
    if len(kids) > 1:
        selected_id = st.selectbox("Child", list(by_id.keys()), format_func=lambda cid: by_id[cid]["full_name"])
        kid = by_id[selected_id]
    else:
        kid = kids[0]

    first_name = kid["full_name"].split()[0]
    credit_view(kid, f"{first_name} has")

    st.subheader("Credit limit")
    st.caption(f"Choose from the current due ({money(kid['current_due'])}) up to {money(PARENT_MAX)}.")
    with st.form(f"limit_{kid['id']}_{kid['credit_limit']}"):
        new_limit = st.number_input(
            "New limit",
            min_value=0.0,
            max_value=float(PARENT_MAX),
            value=float(kid["credit_limit"]),
            step=50.0,
        )
        save = st.form_submit_button("Save limit", type="primary")
    if save:
        try:
            set_limit(user, kid["id"], new_limit)
        except (ValueError, PermissionError) as err:
            st.error(str(err))
        else:
            flash(f"Credit limit is now {money(new_limit)}.")
            st.rerun()
    history(kid["id"])


def order_page(user):
    st.title("New order")
    v = st.session_state.setdefault("ver", 0)
    menu = select("SELECT * FROM menu_items WHERE is_available = 1 ORDER BY category, name")
    if not menu:
        st.info("The menu is empty. Ask an admin to add items.")
        return
    left, right = st.columns([3, 2], gap="large")
    with left:
        cats = sorted({m["category"] for m in menu})
        for tab, cat in zip(st.tabs(cats), cats):
            with tab:
                for menu_item in menu:
                    if menu_item["category"] == cat:
                        label = f"{menu_item['name']} · {money(menu_item['price'])}"
                        st.number_input(label, min_value=0, max_value=50, key=f"q{v}_{menu_item['id']}")

    by_id = {m["id"]: m for m in menu}
    cart = {item_id: st.session_state.get(f"q{v}_{item_id}", 0) for item_id in by_id if st.session_state.get(f"q{v}_{item_id}", 0) > 0}
    total = sum(by_id[item_id]["price"] * qty for item_id, qty in cart.items())

    with right:
        credit = st.radio("Payment", ["Student credit", "Cash"], horizontal=True, key=f"p{v}") == "Student credit"
        student = pick_student(f"s{v}", walk_in=not credit)
        for i, n in cart.items():
            st.write(f"{n} × {by_id[i]['name']} — {money(by_id[i]['price'] * n)}")
        st.subheader(f"Total {money(total)}")
        ok, note = bool(cart), ""
        if credit and not student:
            ok = False
            st.info("Pick a student to charge.")
        elif credit and cart:
            ok, note = check(student, total)
            if note:
                (st.warning if ok else st.error)(note)
        if st.button("Place order", type="primary", disabled=not ok, key=f"b{v}"):
            try:
                order_id, tot, due = place_order(
                    user,
                    cart,
                    "credit" if credit else "cash",
                    student["id"] if student else None,
                )
            except (ValueError, PermissionError) as e:
                st.error(str(e))
            else:
                text = f"Order #{order_id} placed · {money(tot)}"
                if due is not None:
                    text += f" · {student['full_name']} owes {money(due)}"
                st.session_state["ver"] = v + 1
                flash(text, warn=bool(note))
                st.rerun()


def students_page(user):
    st.title("Students")
    s = pick_student("lookup")
    if s:
        credit_view(s, f"{s['full_name'].split()[0]} has")
        history(s["id"])


def today_page(user):
    st.title("Today's orders")
    rows = select(
        "SELECT o.id AS 'Order', o.created_at AS 'Time', COALESCE(u.full_name, 'Walk-in') AS 'Customer', "
        "GROUP_CONCAT(i.quantity || '× ' || i.item_name, ', ') AS 'Items', "
        "o.payment_method AS 'Paid with', o.total AS 'Total' "
        "FROM orders o JOIN order_items i ON i.order_id = o.id "
        "LEFT JOIN students s ON s.id = o.student_id LEFT JOIN users u ON u.id = s.user_id "
        "WHERE date(o.created_at) = date('now', 'localtime') "
        "GROUP BY o.id, o.created_at, u.full_name, o.payment_method, o.total "
        "ORDER BY o.created_at DESC"
    )
    st.metric("Orders today", len(rows))
    show(rows, ["Total"])


def overview_page(user):
    st.title("Overview")
    t = select(
        "SELECT COALESCE(SUM(total), 0) AS sales, COUNT(*) AS n FROM orders "
        "WHERE date(created_at) = date('now', 'localtime')",
        one=True,
    )
    d = select(
        "SELECT COALESCE(SUM(current_due), 0) AS due, "
        "COALESCE(SUM(CASE WHEN current_due > 0 AND current_due >= credit_limit * ? THEN 1 ELSE 0 END), 0) AS near "
        "FROM students",
        (WARN,),
        one=True,
    )
    a, b, c, e = st.columns(4)
    a.metric("Sales today", money(t["sales"]))
    b.metric("Orders today", t["n"])
    c.metric("Outstanding credit", money(d["due"]))
    e.metric("Near or at limit", int(d["near"]))

    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("Revenue, last 14 days")
        rows = select(
            "SELECT date(created_at) AS day, SUM(total) AS revenue FROM orders "
            "WHERE date(created_at) >= date('now', 'localtime', '-13 days') "
            "GROUP BY date(created_at) ORDER BY day"
        )
        if rows:
            st.bar_chart([{"day": str(r["day"]), "revenue": float(r["revenue"])} for r in rows], x="day", y="revenue")
        else:
            st.info("No sales yet.")
    with right:
        st.subheader("Best sellers")
        rows = select("SELECT item_name, SUM(quantity) AS sold FROM order_items GROUP BY item_name ORDER BY sold DESC LIMIT 8")
        if rows:
            st.bar_chart([{"item": r["item_name"], "sold": int(r["sold"])} for r in rows], x="item", y="sold")
        else:
            st.info("No sales yet.")

    st.subheader("Outstanding balances")
    show(
        select(
            "SELECT u.full_name AS 'Student', s.student_code AS 'ID', s.credit_limit AS 'Limit', "
            "s.current_due AS 'Due', "
            "CASE WHEN s.credit_limit > 0 THEN ROUND(s.current_due / s.credit_limit * 100) ELSE 0 END AS 'Used %' "
            "FROM students s JOIN users u ON u.id = s.user_id WHERE s.current_due > 0 ORDER BY s.current_due DESC"
        ),
        ["Limit", "Due"],
    )

    st.subheader("Override credit limit")
    s = pick_student("override")
    if s:
        with st.form(f"override_{s['id']}_{s['credit_limit']}"):
            new = st.number_input("New limit", 0.0, float(ADMIN_MAX), float(s["credit_limit"]), 50.0)
            apply = st.form_submit_button("Apply override", type="primary")
        if apply:
            try:
                set_limit(user, s["id"], new)
            except (ValueError, PermissionError) as e:
                st.error(str(e))
            else:
                flash(f"{s['full_name']}'s limit is now {money(new)}.")
                st.rerun()


def users_page(user):
    st.title("Users")
    users = select("SELECT id, username, full_name, role, is_active, created_at FROM users ORDER BY role, full_name")
    show([{"Username": u["username"], "Name": u["full_name"], "Role": u["role"], "Active": bool(u["is_active"])} for u in users])
    parents = {p["id"]: p["full_name"] for p in select("SELECT p.id, u.full_name FROM parents p JOIN users u ON u.id = p.user_id")}

    with st.expander("Create user"):
        with st.form("create", clear_on_submit=True):
            c1, c2 = st.columns(2)
            username, name = c1.text_input("Username"), c2.text_input("Full name")
            role = c1.selectbox("Role", ["student", "parent", "staff", "admin"])
            password = c2.text_input("Temporary password (8+ characters)", type="password")
            st.caption("Students only")
            c3, c4, c5 = st.columns(3)
            code = c3.text_input("Student ID", placeholder="STU-1004")
            limit = c4.number_input("Credit limit", 0.0, float(ADMIN_MAX), 500.0, 50.0)
            parent = c5.selectbox("Parent", [None] + list(parents), format_func=lambda i: "None" if i is None else parents[i])
            go = st.form_submit_button("Create user", type="primary")
        if go:
            try:
                add_user(username, name, password, role, code, limit, parent)
            except ValueError as e:
                st.error(str(e))
            else:
                flash(f"Created {role} account for {name.strip()}.")
                st.rerun()

    st.subheader("Manage user")
    labels = {u["id"]: f"{u['full_name']} ({u['username']}, {u['role']})" for u in users}
    uid = st.selectbox("User", list(labels), format_func=labels.get)
    active = next(u for u in users if u["id"] == uid)["is_active"]
    c1, c2 = st.columns(2, gap="large")
    if c1.button("Disable account" if active else "Enable account"):
        if uid == user["id"]:
            st.error("You can't disable your own account.")
        else:
            run("UPDATE users SET is_active = ? WHERE id = ?", (0 if active else 1, uid))
            flash("Account updated.")
            st.rerun()
    with c2.form(f"reset_{uid}", clear_on_submit=True):
        new_pw = st.text_input("New password", type="password")
        if st.form_submit_button("Reset password"):
            if len(new_pw) < 8:
                st.error("Password must be at least 8 characters.")
            else:
                run("UPDATE users SET password_hash = ? WHERE id = ?", (hash_pw(new_pw), uid))
                flash("Password reset.")
                st.rerun()


def menu_page(user):
    st.title("Menu")
    items = select("SELECT * FROM menu_items ORDER BY category, name")
    formatted_items = [
        {
            "Item": m["name"],
            "Category": m["category"],
            "Price": m["price"],
            "Available": bool(m["is_available"]),
        }
        for m in items
    ]
    show(formatted_items, ["Price"])

    by_id = {m["id"]: m for m in items}
    pick = st.selectbox(
        "Add or edit",
        [None] + list(by_id),
        format_func=lambda i: "+ New item" if i is None else by_id[i]["name"],
    )
    cur = by_id.get(pick, {"name": "", "category": "", "price": 0, "is_available": 1})
    with st.form(f"item_{pick}"):
        c1, c2, c3 = st.columns([2, 1, 1])
        name, cat = c1.text_input("Name", cur["name"]), c2.text_input("Category", cur["category"])
        price = c3.number_input("Price", 0.0, value=float(cur["price"]), step=5.0)
        available = st.checkbox("Available for sale", bool(cur["is_available"]))
        save = st.form_submit_button("Save", type="primary")
    if save:
        if not name.strip() or not cat.strip() or price <= 0:
            st.error("Enter a name, a category and a price above zero.")
        else:
            try:
                if pick is None:
                    run(
                        "INSERT INTO menu_items (name, category, price, is_available) VALUES (?, ?, ?, ?)",
                        (name.strip(), cat.strip(), price, int(available)),
                    )
                else:
                    run(
                        "UPDATE menu_items SET name = ?, category = ?, price = ?, is_available = ? WHERE id = ?",
                        (name.strip(), cat.strip(), price, int(available), pick),
                    )
            except sqlite3.IntegrityError:
                st.error("Another item already uses that name.")
            else:
                flash(f"Saved {name.strip()}.")
                st.rerun()


PORTALS = {
    "admin": {"Overview": overview_page, "Users": users_page, "Menu": menu_page, "New order": order_page},
    "staff": {"New order": order_page, "Students": students_page, "Today's orders": today_page},
    "student": {"My account": student_page},
    "parent": {"My child": parent_page},
}


def login_page():
    st.markdown(
        "<style>section[data-testid='stSidebar'], [data-testid='stSidebarCollapsedControl']{display:none}</style>",
        unsafe_allow_html=True,
    )
    _, mid, _ = st.columns([1, 1.2, 1])
    with mid:
        st.title("Student Cafe")
        with st.form("login"):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            go = st.form_submit_button("Sign in", type="primary")
        if go:
            row = select("SELECT * FROM users WHERE username = ? AND is_active = 1", (username.strip().lower(),), one=True)
            if row and verify(password, row["password_hash"]):
                st.session_state["uid"] = row["id"]
                st.rerun()
            st.error("Wrong username or password, or the account is disabled.")
        with st.expander("Demo accounts"):
            st.markdown(
                "`admin` / `admin123`  \n`staff` / `staff123`  \n`parent` / `parent123`  \n"
                "`S01`, `S02`, `S03` (students) / `student123`"
            )


def main():
    try:
        setup()
        uid = st.session_state.get("uid")
        user = (
            select("SELECT id, username, full_name, role FROM users WHERE id = ? AND is_active = 1", (uid,), one=True)
            if uid
            else None
        )
    except sqlite3.Error as e:
        st.error(f"SQLite error: {e}")
        st.stop()

    if not user:
        login_page()
        return

    pages = PORTALS[user["role"]]
    with st.sidebar:
        st.markdown(f"**{user['full_name']}**  \n{user['role'].title()}")
        choice = st.radio("Go to", list(pages), label_visibility="collapsed")
        if st.button("Sign out"):
            st.session_state.pop("uid", None)
            st.rerun()

    msg = st.session_state.pop("msg", None)
    if msg:
        (st.warning if msg[1] else st.success)(msg[0])
    pages[choice](user)


if __name__ == "__main__":
    main()
