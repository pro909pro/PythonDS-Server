
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import json
import logging

app = FastAPI(title="Python DS Call Server")

users = {}

logging.basicConfig(level=logging.INFO)


@app.get("/")
async def home():
    return {
        "app": "Python DS",
        "server": "online",
        "connected_users": len(users)
    }


@app.get("/status")
async def status():
    return {
        "status": "online",
        "users_online": len(users)
    }


@app.websocket("/call/{username}")
async def call_socket(websocket: WebSocket, username: str):

    if not username or len(username) > 32:
        await websocket.close(code=1008)
        return

    await websocket.accept()

    old_connection = users.get(username)
    users[username] = websocket

    if old_connection and old_connection is not websocket:
        await old_connection.close()

    logging.info("%s подключился", username)

    try:
        while True:
            raw_data = await websocket.receive_text()

            if len(raw_data) > 100_000:
                continue

            try:
                message = json.loads(raw_data)
            except json.JSONDecodeError:
                continue

            if not isinstance(message, dict):
                continue

            target = message.get("to")
            msg_type = message.get("type")
            data = message.get("data")

            if not isinstance(target, str):
                continue

            if msg_type not in (
                "offer",
                "answer",
                "ice",
                "hangup",
                "reject"
            ):
                continue

            target_socket = users.get(target)

            if target_socket:
                try:
                    await target_socket.send_text(json.dumps({
                        "from": username,
                        "type": msg_type,
                        "data": data
                    }))
                except Exception:
                    logging.warning(
                        "Ошибка отправки пользователю %s",
                        target
                    )

    except WebSocketDisconnect:
        logging.info("%s отключился", username)

    except Exception:
        logging.exception("Ошибка соединения")

    finally:
        if users.get(username) is websocket:
            del users[username]
