cat > main.py <<'PY'
import json
import os
import uuid
import hmac
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, Request, HTTPException
from azure.identity import DefaultAzureCredential
from azure.storage.queue import QueueClient

app = FastAPI(
    title="AI Film Director API",
    version="0.1.0"
)

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
WEBHOOK_SECRET = os.environ["TELEGRAM_WEBHOOK_SECRET"]
STORAGE_ACCOUNT = os.environ["AZURE_STORAGE_ACCOUNT_NAME"]
QUEUE_NAME = os.getenv("AZURE_STORAGE_QUEUE_NAME", "production-jobs")

credential = DefaultAzureCredential()


def get_queue_client():
    return QueueClient(
        account_url=f"https://{STORAGE_ACCOUNT}.queue.core.windows.net",
        queue_name=QUEUE_NAME,
        credential=credential
    )


async def send_telegram_message(chat_id: int, text: str):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(
            url,
            json={
                "chat_id": chat_id,
                "text": text
            }
        )
        response.raise_for_status()


def enqueue_job(prompt: str, video_format: str, update_id: int):
    job = {
        "job_id": str(uuid.uuid4()),
        "project_id": str(uuid.uuid4()),
        "type": video_format,
        "prompt": prompt,
        "status": "queued",
        "director": "qwen3",
        "source": "telegram",
        "telegram_update_id": update_id,
        "created_at": datetime.now(timezone.utc).isoformat()
    }

    with get_queue_client() as queue:
        queue.send_message(json.dumps(job, ensure_ascii=True))

    return job


@app.get("/")
async def root():
    return {
        "service": "AI Film Director API",
        "status": "running"
    }


@app.get("/health")
async def health():
    return {"status": "healthy"}


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    supplied_secret = request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token", ""
    )

    if not hmac.compare_digest(supplied_secret, WEBHOOK_SECRET):
        raise HTTPException(status_code=403, detail="Invalid webhook secret")

    update = await request.json()

    message = update.get("message") or update.get("edited_message")

    if not message or not message.get("text"):
        return {"ok": True}

    chat_id = message["chat"]["id"]
    text = message["text"].strip()

    parts = text.split(maxsplit=1)
    command = parts[0].split("@")[0].lower()
    prompt = parts[1].strip() if len(parts) > 1 else ""

    if command in ("/start", "/help"):
        await send_telegram_message(
            chat_id,
            "Welcome to AI Film Studio!\n\n"
            "Available commands:\n"
            "/create <idea> - Create a video project\n"
            "/short <idea> - Create a short-form video\n"
            "/long <idea> - Create a long-form video\n"
            "/help - Show this help message\n\n"
            "Your production requests will be sent to the cloud queue."
        )

    elif command in ("/create", "/short", "/long"):
        if not prompt:
            await send_telegram_message(
                chat_id,
                f"Please provide a video idea.\nExample: {command} "
                "A cinematic journey through ancient Egypt"
            )
            return {"ok": True}

        video_format = {
            "/create": "undecided",
            "/short": "short",
            "/long": "long"
        }[command]

        try:
            job = enqueue_job(
                prompt=prompt[:4000],
                video_format=video_format,
                update_id=update.get("update_id", 0)
            )
        except Exception:
            # Let Telegram retry the update if queue submission fails.
            raise HTTPException(
                status_code=503,
                detail="Production queue temporarily unavailable"
            )

        await send_telegram_message(
            chat_id,
            "Your production request has been received!\n\n"
            f"Job ID: {job['job_id']}\n"
            f"Format: {video_format}\n"
            "Status: Queued\n\n"
            "The GPU production worker will be connected in a later stage."
        )

    else:
        await send_telegram_message(
            chat_id,
            "That command is not enabled yet. Send /help to see available commands."
        )

    return {"ok": True}
