#!/usr/bin/env python3
"""
MEHEDI VAI - Group Live Music Bot
---------------------------------
Group er live (voice chat) e gaan bajay.

Kivabe kaj kore:
- Ekta alada "assistant" Telegram account live e dhuke gaan bajay.
  (Sadharon bot live e dhukte pare na, tai assistant account lage.)
- Group e keu /play likhe gaaner audio file e reply dile,
  ba /play <mp3 link> dile, gaan live e bajbe.
- Ekta gaan cholle porer gula queue te thakbe.

Commands:
    /play  - gaaner audio te reply diye, ba /play <mp3 link>
    /pause - gaan thamano
    /resume- abar chalano
    /skip  - porer gaane jaoa
    /stop  - gaan bondho kore live theke ber hoa
    /queue - queue te ki ki ache
    /ping  - bot live ache kina

Chalano (Railway Variables e bosate hobe):
    API_ID, API_HASH  -> my.telegram.org theke
    SESSION_STRING    -> gen_session.py chaliye assistant account er
                         session string (KAUK E DIO NA, chat eo na)
"""

import asyncio
import os
import sys
from collections import defaultdict, deque

from pyrogram import Client, filters
from pytgcalls import PyTgCalls, idle
from pytgcalls.types import AudioQuality, MediaStream, StreamEnded

API_ID = os.environ.get("API_ID", "").strip()
API_HASH = os.environ.get("API_HASH", "").strip()
SESSION_STRING = os.environ.get("SESSION_STRING", "").strip()

if not (API_ID and API_HASH and SESSION_STRING):
    print("ERROR: API_ID, API_HASH, SESSION_STRING lagbe. README_BANGLA.txt poro.")
    sys.exit(1)

LOOP = asyncio.new_event_loop()
asyncio.set_event_loop(LOOP)

app = Client(
    "mehedi_music_assistant",
    api_id=int(API_ID),
    api_hash=API_HASH,
    session_string=SESSION_STRING,
)
call = PyTgCalls(app)

def _pick_best(query, entries):
    """Search result gula theke query-r sathe sobcheye mile emon gaan bacho."""
    import re as _re

    def words(text):
        return set(_re.findall(r"[a-z0-9]+", (text or "").lower()))

    qwords = words(query)
    bad = {"slowed", "reverb", "lofi", "dj", "remix", "cover", "karaoke",
           "nightcore", "bass", "boosted", "8d", "mashup", "ringtone"}
    best, best_score = None, -10**9
    for entry in entries:
        if not entry:
            continue
        title = entry.get("title") or ""
        twords = words(title)
        score = len(qwords & twords) * 10
        # Query te na thakle slowed/dj/remix type version bad dao
        score -= len((bad & twords) - qwords) * 8
        dur = entry.get("duration") or 0
        if 60 <= dur <= 600:
            score += 3
        elif dur and dur < 45:
            score -= 10
        elif dur > 900:
            score -= 10
        if score > best_score:
            best, best_score = entry, score
    return best


def search_and_download(query):
    """Gaaner naam diye khuje audio download kore.

    Age YouTube e 5 ta result khuje query-r sathe sobcheye mile
    emon ta bache (slowed/dj/remix bad diye); YouTube block korle
    SoundCloud backup. Direct link dile setai download kore.
    """
    import glob

    import yt_dlp

    os.makedirs("downloads", exist_ok=True)
    opts = {
        "format": "bestaudio[ext=m4a][abr<=64]/bestaudio[abr<=64]/bestaudio/best",
        "outtmpl": "downloads/%(id)s.%(ext)s",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "max_filesize": 60 * 1024 * 1024,
        "socket_timeout": 30,
        "retries": 2,
    }
    if query.startswith("http"):
        targets = [query]
    else:
        targets = [f"ytsearch5:{query}", f"scsearch5:{query}"]

    last_error = None
    for target in targets:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                if "search" in target and not target.startswith("http"):
                    flat = dict(opts, extract_flat=True)
                    with yt_dlp.YoutubeDL(flat) as ydl2:
                        info = ydl2.extract_info(target, download=False)
                    entries = [e for e in (info.get("entries") or []) if e]
                    if not entries:
                        last_error = "gaan pawa gelo na"
                        continue
                    chosen = _pick_best(query, entries)
                    url = chosen.get("webpage_url") or chosen.get("url")
                    info = ydl.extract_info(url, download=True)
                    entry = info
                else:
                    info = ydl.extract_info(target, download=True)
                    entry = info["entries"][0] if info.get("entries") else info
                path = None
                for dl in entry.get("requested_downloads") or []:
                    if dl.get("filepath") and os.path.exists(dl["filepath"]):
                        path = dl["filepath"]
                        break
                if not path:
                    guessed = ydl.prepare_filename(entry)
                    if os.path.exists(guessed):
                        path = guessed
                    else:
                        found = glob.glob(f"downloads/{entry.get('id')}.*")
                        path = found[0] if found else None
                if path:
                    return entry.get("title") or query, path
                last_error = "download howa file pawa gelo na"
        except Exception as e:
            last_error = e
    raise RuntimeError(str(last_error)[:300])


# chat_id -> deque of (title, source)
QUEUES = defaultdict(deque)
# chat_id -> (title, source) ekhon bajche
NOW_PLAYING = {}


def make_light(source):
    """Gaan agei halka baniye nao, jate live e sound na atkay."""
    import subprocess
    if not isinstance(source, str) or source.startswith("http"):
        return source
    if source.endswith(".light.ogg"):
        return source
    out = source + ".light.ogg"
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", source, "-vn", "-ac", "1", "-ar", "24000",
             "-c:a", "libopus", "-b:a", "32k", out],
            check=True, capture_output=True, timeout=120)
        return out
    except Exception:
        return source


async def play_next(chat_id):
    """Queue theke porer gaan bajao, na thakle live theke ber hao."""
    if QUEUES[chat_id]:
        title, source = QUEUES[chat_id].popleft()
        source = await asyncio.get_running_loop().run_in_executor(None, make_light, source)
        NOW_PLAYING[chat_id] = (title, source)
        await call.play(chat_id, MediaStream(source, audio_parameters=AudioQuality.LOW, video_flags=MediaStream.Flags.IGNORE))
        await app.send_message(chat_id, f"🎵 Ekhon bajche: {title}")
    else:
        NOW_PLAYING.pop(chat_id, None)
        try:
            await call.leave_call(chat_id)
        except Exception:
            pass


@call.on_update()
async def stream_ended(client, update):
    if isinstance(update, StreamEnded):
        await play_next(update.chat_id)


@app.on_message(filters.command("ping") & (filters.group | filters.channel))
async def ping(client, message):
    await message.reply("🏓 Music bot live ache! /play diye gaan chalao.")


@app.on_message(filters.command("help") & (filters.group | filters.channel))
async def help_cmd(client, message):
    await message.reply(
        "🎵 MEHEDI VAI Music Bot\n\n"
        "/play <gaaner naam> - naam likhlei gaan bajbe\n"
        "Audio/video file e reply diye /play - file er gaan bajbe\n"
        "/pause - gaan thamano\n"
        "/resume - abar chalano\n"
        "/skip - porer gaan\n"
        "/stop - bondho kore live theke ber hoa\n"
        "/queue - queue dekha\n"
        "Voice message e gaaner naam bollei gaan bajbe\n\n"
        "Age group e live (voice chat) chalu korte hobe."
    )


def transcribe_voice(path):
    """Voice file theke gaaner naam bujhe nao (Bangla + English)."""
    import subprocess
    import speech_recognition as sr
    wav = path + ".wav"
    subprocess.run(["ffmpeg", "-y", "-i", path, "-ar", "16000", "-ac", "1", wav],
                   check=True, capture_output=True)
    rec = sr.Recognizer()
    with sr.AudioFile(wav) as src:
        audio = rec.record(src)
    for lang in ("bn-BD", "en-US"):
        try:
            text = rec.recognize_google(audio, language=lang).strip()
            if text:
                return text
        except Exception:
            pass
    return ""


@app.on_message(filters.voice & (filters.group | filters.channel))
async def voice_cmd(client, message):
    """Voice message e gaaner naam bollei gaan bajbe."""
    chat_id = message.chat.id
    status = await message.reply("🎤 Voice shunchi...")
    try:
        path = await message.download(file_name="downloads/")
        query = await asyncio.get_running_loop().run_in_executor(
            None, transcribe_voice, path)
    except Exception as e:
        await status.edit(f"❌ Voice bujhte parlam na: {e}")
        return
    if not query:
        await status.edit("❌ Voice e gaaner naam bujhlam na. Abar bolo, ba /play diye naam lekho.")
        return
    await status.edit(f"🔍 Gaan khujchi: {query}")
    try:
        title, source = await asyncio.get_running_loop().run_in_executor(
            None, search_and_download, query)
    except Exception:
        await status.edit("❌ Gaan pawa gelo na. Naam ta abar bolo, ba /play diye lekho.")
        return
    await status.delete()
    if chat_id in NOW_PLAYING:
        QUEUES[chat_id].append((title, source))
        await message.reply(f"📥 Queue te jog holo ({len(QUEUES[chat_id])} number e): {title}")
        return
    NOW_PLAYING[chat_id] = (title, source)
    try:
        source = await asyncio.get_running_loop().run_in_executor(None, make_light, source)
        await call.play(chat_id, MediaStream(source, audio_parameters=AudioQuality.LOW, video_flags=MediaStream.Flags.IGNORE))
    except Exception as e:
        NOW_PLAYING.pop(chat_id, None)
        await message.reply(
            "❌ Live e dhukte parlam na. Age live (voice chat) chalu kore abar try koro.\n"
            f"Error: {e}")
        return
    await message.reply(f"🎵 Ekhon bajche: {title}")


@app.on_message(filters.command("play") & (filters.group | filters.channel))
async def play_cmd(client, message):
    chat_id = message.chat.id
    title = None
    source = None

    reply = message.reply_to_message
    if reply and (reply.audio or reply.voice or reply.video or reply.video_note or reply.document):
        media = reply.audio or reply.voice or reply.video or reply.video_note or reply.document
        title = getattr(media, "title", None) or getattr(media, "file_name", None) or "Gaan"
        status = await message.reply("⬇️ Gaan download hocche...")
        try:
            source = await reply.download(file_name="downloads/")
        except Exception as e:
            await status.edit(f"❌ Download holo na: {e}")
            return
        await status.delete()
    elif len(message.command) > 1:
        query = " ".join(message.command[1:])
        if query.startswith("http") and query.lower().endswith((".mp3", ".m4a", ".ogg", ".wav")):
            source = query
            title = source.rsplit("/", 1)[-1] or "Gaan"
        else:
            status = await message.reply(f"🔍 Gaan khujchi: {query}")
            try:
                title, source = await asyncio.get_running_loop().run_in_executor(
                    None, search_and_download, query
                )
            except Exception:
                await status.edit(
                    "❌ Gaan pawa gelo na. Naam ta ektu bodle abar try koro, "
                    "ba audio/video file e reply diye /play lekho."
                )
                return
            await status.delete()
    else:
        await message.reply(
            "🎵 Gaaner naam likho: /play <gaaner naam>\n"
            "ba audio/video file e reply diye /play lekho."
        )
        return

    if chat_id in NOW_PLAYING:
        QUEUES[chat_id].append((title, source))
        await message.reply(f"📥 Queue te jog holo ({len(QUEUES[chat_id])} number e): {title}")
        return

    NOW_PLAYING[chat_id] = (title, source)
    try:
        source = await asyncio.get_running_loop().run_in_executor(None, make_light, source)
        await call.play(chat_id, MediaStream(source, audio_parameters=AudioQuality.LOW, video_flags=MediaStream.Flags.IGNORE))
    except Exception as e:
        NOW_PLAYING.pop(chat_id, None)
        await message.reply(
            "❌ Live e dhukte parlam na. Age group e live (voice chat) "
            f"chalu kore abar try koro.\nError: {e}"
        )
        return
    await message.reply(f"🎵 Ekhon bajche: {title}")


@app.on_message(filters.command("pause") & (filters.group | filters.channel))
async def pause_cmd(client, message):
    try:
        await call.pause(message.chat.id)
        await message.reply("⏸ Gaan thamano holo. /resume dile abar bajbe.")
    except Exception:
        await message.reply("❌ Ekhon kono gaan bajche na.")


@app.on_message(filters.command("resume") & (filters.group | filters.channel))
async def resume_cmd(client, message):
    try:
        await call.resume(message.chat.id)
        await message.reply("▶️ Abar bajche!")
    except Exception:
        await message.reply("❌ Ekhon kono gaan thamano nai.")


@app.on_message(filters.command("skip") & (filters.group | filters.channel))
async def skip_cmd(client, message):
    if message.chat.id not in NOW_PLAYING:
        await message.reply("❌ Ekhon kono gaan bajche na.")
        return
    await message.reply("⏭ Porer gaane gelam.")
    await play_next(message.chat.id)


@app.on_message(filters.command("stop") & (filters.group | filters.channel))
async def stop_cmd(client, message):
    chat_id = message.chat.id
    QUEUES[chat_id].clear()
    NOW_PLAYING.pop(chat_id, None)
    try:
        await call.leave_call(chat_id)
    except Exception:
        pass
    await message.reply("🛑 Gaan bondho, live theke ber holam.")


@app.on_message(filters.command("volume") & (filters.group | filters.channel))
async def volume_cmd(client, message):
    if len(message.command) < 2 or not message.command[1].isdigit():
        await message.reply("🔊 Volume likho: /volume 50 (0 theke 200)")
        return
    volume = max(0, min(200, int(message.command[1])))
    try:
        await call.change_volume_call(message.chat.id, volume)
    except Exception as e:
        await message.reply(f"❌ Volume change holo na. Age gaan chalao.\nError: {e}")
        return
    await message.reply(f"🔊 Volume ekhon {volume}%")


@app.on_message(filters.command("mute") & (filters.group | filters.channel))
async def mute_cmd(client, message):
    try:
        await call.mute(message.chat.id)
        await message.reply("🔇 Gaan mute holo. /unmute dile abar bajbe.")
    except Exception as e:
        await message.reply(f"❌ Mute holo na.\nError: {e}")


@app.on_message(filters.command("unmute") & (filters.group | filters.channel))
async def unmute_cmd(client, message):
    try:
        await call.unmute(message.chat.id)
        await message.reply("🔊 Gaan abar bajche.")
    except Exception as e:
        await message.reply(f"❌ Unmute holo na.\nError: {e}")


@app.on_message(filters.command("queue") & (filters.group | filters.channel))
async def queue_cmd(client, message):
    chat_id = message.chat.id
    lines = []
    if chat_id in NOW_PLAYING:
        lines.append(f"🎵 Ekhon bajche: {NOW_PLAYING[chat_id][0]}")
    for i, (title, _) in enumerate(QUEUES[chat_id], 1):
        lines.append(f"{i}. {title}")
    await message.reply("\n".join(lines) if lines else "Queue khali. /play diye gaan chalao.")


async def main():
    await app.start()
    await call.start()
    me = await app.get_me()
    print(f"Music assistant chalu: @{me.username or me.first_name}")
    await idle()


if __name__ == "__main__":
    LOOP.run_until_complete(main())
