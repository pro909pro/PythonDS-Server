
from fastapi import (
    FastAPI,
    HTTPException,
    WebSocket,
    WebSocketDisconnect
)
from pydantic import BaseModel
import sqlite3
import os
import secrets
import hashlib
from datetime import datetime

app = FastAPI(title="Python DS Server")

DB = os.environ.get("DATABASE_PATH", "python_ds.db")

# Активные подключения для сигнализации звонков
active_calls = {}


# ============== DATABASE ==============

def connect():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    con = connect()
    cur = con.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS friend_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender INTEGER NOT NULL,
            receiver INTEGER NOT NULL,
            status TEXT DEFAULT 'pending',
            UNIQUE(sender, receiver)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender INTEGER NOT NULL,
            receiver INTEGER NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL
        )
    """)

    con.commit()
    con.close()


# ============== MODELS ==============

class AuthData(BaseModel):
    username: str
    password: str


class FriendData(BaseModel):
    username: str


class MessageData(BaseModel):
    receiver: int
    content: str


# ============== SECURITY ==============

def make_hash(password, salt):
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode(),
        bytes.fromhex(salt),
        200000
    ).hex()


def get_user(token):
    con = connect()

    row = con.execute(
        "SELECT user_id FROM sessions WHERE token=?",
        (token,)
    ).fetchone()

    con.close()

    if not row:
        raise HTTPException(401, "Нужно войти")

    return row["user_id"]


# ============== STARTUP ==============

@app.on_event("startup")
def startup():
    init_db()


# ============== HOME ==============

@app.get("/")
def home():
    return {
        "app": "Python DS",
        "server": "online"
    }


@app.get("/status")
def status():
    con = connect()

    count = con.execute(
        "SELECT COUNT(*) FROM users"
    ).fetchone()[0]

    con.close()

    return {
        "status": "online",
        "registered_users": count,
        "active_call_connections": len(active_calls)
    }


# ============== REGISTER ==============

@app.post("/register")
def register(data: AuthData):
    username = data.username.strip()

    if len(username) < 3 or len(username) > 32:
        raise HTTPException(
            400,
            "Имя должно быть от 3 до 32 символов"
        )

    if len(data.password) < 8 or len(data.password) > 128:
        raise HTTPException(
            400,
            "Пароль должен быть от 8 до 128 символов"
        )

    salt = secrets.token_hex(16)
    password_hash = make_hash(data.password, salt)

    con = connect()

    try:
        con.execute("""
            INSERT INTO users(username,password_hash,salt)
            VALUES(?,?,?)
        """, (username, password_hash, salt))

        con.commit()

    except sqlite3.IntegrityError:
        raise HTTPException(409, "Имя уже занято")

    finally:
        con.close()

    return {"ok": True}


# ============== LOGIN ==============

@app.post("/login")
def login(data: AuthData):
    con = connect()

    user = con.execute("""
        SELECT id,password_hash,salt
        FROM users
        WHERE username=?
    """, (data.username.strip(),)).fetchone()

    if not user:
        con.close()
        raise HTTPException(401, "Неверное имя или пароль")

    if make_hash(data.password, user["salt"]) != user["password_hash"]:
        con.close()
        raise HTTPException(401, "Неверное имя или пароль")

    token = secrets.token_urlsafe(32)

    con.execute("""
        INSERT INTO sessions(token,user_id)
        VALUES(?,?)
    """, (token, user["id"]))

    con.commit()
    con.close()

    return {
        "ok": True,
        "token": token,
        "user_id": user["id"],
        "username": data.username.strip()
    }


# ============== ADD FRIEND ==============

@app.post("/friends/request")
def send_friend(data: FriendData, token: str):
    user_id = get_user(token)

    con = connect()

    target = con.execute(
        "SELECT id FROM users WHERE username=?",
        (data.username.strip(),)
    ).fetchone()

    if not target:
        con.close()
        raise HTTPException(404, "Пользователь не найден")

    if target["id"] == user_id:
        con.close()
        raise HTTPException(400, "Нельзя добавить себя")

    exists = con.execute("""
        SELECT id FROM friend_requests
        WHERE (sender=? AND receiver=?)
        OR (sender=? AND receiver=?)
    """, (
        user_id,
        target["id"],
        target["id"],
        user_id
    )).fetchone()

    if exists:
        con.close()
        raise HTTPException(409, "Заявка уже существует")

    con.execute("""
        INSERT INTO friend_requests(sender,receiver)
        VALUES(?,?)
    """, (user_id, target["id"]))

    con.commit()
    con.close()

    return {"ok": True}


# ============== FRIENDS ==============

@app.get("/friends")
def friends(token: str):
    user_id = get_user(token)

    con = connect()

    rows = con.execute("""
        SELECT users.id, users.username
        FROM friend_requests
        JOIN users ON users.id =
            CASE
                WHEN friend_requests.sender=?
                THEN friend_requests.receiver
                ELSE friend_requests.sender
            END
        WHERE (
            friend_requests.sender=?
            OR friend_requests.receiver=?
        )
        AND friend_requests.status='accepted'
    """, (
        user_id,
        user_id,
        user_id
    )).fetchall()

    con.close()

    return [dict(row) for row in rows]


# ============== REQUESTS ==============

@app.get("/requests")
def requests(token: str):
    user_id = get_user(token)

    con = connect()

    rows = con.execute("""
        SELECT friend_requests.id, users.username
        FROM friend_requests
        JOIN users ON users.id=friend_requests.sender
        WHERE friend_requests.receiver=?
        AND friend_requests.status='pending'
    """, (user_id,)).fetchall()

    con.close()

    return [dict(row) for row in rows]


@app.post("/requests/{request_id}/accept")
def accept_request(request_id: int, token: str):
    user_id = get_user(token)

    con = connect()

    cur = con.execute("""
        UPDATE friend_requests
        SET status='accepted'
        WHERE id=?
        AND receiver=?
        AND status='pending'
    """, (request_id, user_id))

    con.commit()
    con.close()

    if cur.rowcount == 0:
        raise HTTPException(404, "Заявка не найдена")

    return {"ok": True}


@app.post("/requests/{request_id}/reject")
def reject_request(request_id: int, token: str):
    user_id = get_user(token)

    con = connect()

    cur = con.execute("""
        DELETE FROM friend_requests
        WHERE id=?
        AND receiver=?
        AND status='pending'
    """, (request_id, user_id))

    con.commit()
    con.close()

    if cur.rowcount == 0:
        raise HTTPException(404, "Заявка не найдена")

    return {"ok": True}


# ============== MESSAGES ==============

@app.get("/messages/{friend_id}")
def get_messages(friend_id: int, token: str):
    user_id = get_user(token)

    con = connect()

    friendship = con.execute("""
        SELECT id FROM friend_requests
        WHERE (
            (sender=? AND receiver=?)
            OR (sender=? AND receiver=?)
        )
        AND status='accepted'
    """, (
        user_id,
        friend_id,
        friend_id,
        user_id
    )).fetchone()

    if not friendship:
        con.close()
        raise HTTPException(403, "Вы не друзья")

    rows = con.execute("""
        SELECT sender, receiver, content, created_at
        FROM messages
        WHERE (
            (sender=? AND receiver=?)
            OR (sender=? AND receiver=?)
        )
        ORDER BY id ASC
    """, (
        user_id,
        friend_id,
        friend_id,
        user_id
    )).fetchall()

    con.close()

    return [dict(row) for row in rows]


@app.post("/messages")
def send_message(data: MessageData, token: str):
    user_id = get_user(token)
    content = data.content.strip()

    if not content or len(content) > 2000:
        raise HTTPException(400, "Проверь длину сообщения")

    con = connect()

    friendship = con.execute("""
        SELECT id FROM friend_requests
        WHERE (
            (sender=? AND receiver=?)
            OR (sender=? AND receiver=?)
        )
        AND status='accepted'
    """, (
        user_id,
        data.receiver,
        data.receiver,
        user_id
    )).fetchone()

    if not friendship:
        con.close()
        raise HTTPException(403, "Вы не друзья")

    created_at = datetime.now().strftime(
        "%d.%m.%Y %H:%M"
    )

    con.execute("""
        INSERT INTO messages(
            sender,receiver,content,created_at
        )
        VALUES(?,?,?,?)
    """, (
        user_id,
        data.receiver,
        content,
        created_at
    ))

    con.commit()
    con.close()

    return {"ok": True}


# ============== VOICE CALL SIGNALING ==============

@app.websocket("/ws/call/{token}")
async def voice_call(websocket: WebSocket, token: str):

    try:
        user_id = get_user(token)
    except Exception:
        await websocket.close(code=1008)
        return

    await websocket.accept()

    active_calls[user_id] = websocket

    try:
        while True:
            data = await websocket.receive_json()

            receiver = data.get("to")
            call_type = data.get("type")

            if not isinstance(receiver, int):
                continue

            if call_type not in (
                "offer",
                "answer",
                "ice",
                "hangup"
            ):
                continue

            con = connect()

            friendship = con.execute("""
                SELECT id FROM friend_requests
                WHERE (
                    (sender=? AND receiver=?)
                    OR (sender=? AND receiver=?)
                )
                AND status='accepted'
            """, (
                user_id,
                receiver,
                receiver,
                user_id
            )).fetchone()

            con.close()

            if not friendship:
                continue

            target = active_calls.get(receiver)

            if target:
                try:
                    await target.send_json({
                        "from": user_id,
                        "type": call_type,
                        "data": data.get("data")
                    })
                except Exception:
                    active_calls.pop(receiver, None)

    except WebSocketDisconnect:
        pass

    except Exception as e:
        print("Call signaling error:", e)

    finally:
        if active_calls.get(user_id) is websocket:
            del active_calls[user_id]


# ============== RUN ==============

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 8000))
    )
