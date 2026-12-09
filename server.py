            raise HTTPException(status_code=403, detail="Вы не друзья")

        rows = con.execute(
            """
            SELECT sender, receiver, content, created_at
            FROM messages
            WHERE (sender = %s AND receiver = %s)
               OR (sender = %s AND receiver = %s)
            ORDER BY id ASC
            """,
            (user_id, friend_id, friend_id, user_id),
        ).fetchall()

    return rows


@app.post("/messages")
def send_message(data: MessageData, token: str):
    user_id = get_user(token)
    content = data.content.strip()

    if not content or len(content) > 2000:
        raise HTTPException(status_code=400, detail="Проверь длину сообщения")

    with connect() as con:
        friendship = con.execute(
            """
            SELECT id FROM friend_requests
            WHERE ((sender = %s AND receiver = %s)
                OR (sender = %s AND receiver = %s))
              AND status = 'accepted'
            """,
            (user_id, data.receiver, data.receiver, user_id),
        ).fetchone()

        if not friendship:
            raise HTTPException(status_code=403, detail="Вы не друзья")

        created_at = datetime.now().strftime("%d.%m.%Y %H:%M")
        con.execute(
            """
            INSERT INTO messages(sender, receiver, content, created_at)
            VALUES (%s, %s, %s, %s)
            """,
            (user_id, data.receiver, content, created_at),
        )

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

            if call_type not in ("offer", "answer", "ice", "hangup"):
                continue

            with connect() as con:
                friendship = con.execute(
                    """
                    SELECT id FROM friend_requests
                    WHERE ((sender = %s AND receiver = %s)
                        OR (sender = %s AND receiver = %s))
                      AND status = 'accepted'
                    """,
                    (user_id, receiver, receiver, user_id),
                ).fetchone()

            if not friendship:
                continue

            target = active_calls.get(receiver)
            if target:
                try:
                    await target.send_json(
                        {
                            "from": user_id,
                            "type": call_type,
                            "data": data.get("data"),
                        }
                    )
                except Exception:
                    if active_calls.get(receiver) is target:
                        active_calls.pop(receiver, None)

    except WebSocketDisconnect:
        pass
    except Exception as e:
        print("Call signaling error:", e)
    finally:
        if active_calls.get(user_id) is websocket:
            active_calls.pop(user_id, None)


# ============== RUN LOCALLY ==============

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 8000)),
    )
