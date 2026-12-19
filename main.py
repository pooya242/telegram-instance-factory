import os
import json
import shutil
import subprocess
import logging
from pathlib import Path
from dotenv import load_dotenv
from telegram import (
    Update, ReplyKeyboardMarkup, ReplyKeyboardRemove,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}

BASE_DIR = Path("/root/instances")
TEMPLATE_DIR = BASE_DIR / "template"
INSTANCES_DIR = BASE_DIR
INCOMING_DIR = BASE_DIR / "handoff" / "incoming"
DONE_DIR = BASE_DIR / "handoff" / "done"
REGISTRY_FILE = BASE_DIR / "instances_registry.json"
PYTHON_BIN = "/root/instances/shop/venv/bin/python"

SYSTEM_DIRS = {"mother", "factory", "template", "handoff", ".system_generated"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

BTN_LIST = "📋 لیست بات‌ها"
BTN_SCAN = "🔄 اسکن پوشه‌ی جدید"
BTN_CLOSE = "❌ جمع کردن کیبورد"
BTN_EXPORT_SELF = "📄 فایل متنی بات مادر"
BTN_EXPORT_SYSTEM = "📦 فایل متنی کل سیستم"

MAIN_KEYBOARD = ReplyKeyboardMarkup(
    [[BTN_LIST, BTN_SCAN], [BTN_EXPORT_SELF], [BTN_EXPORT_SYSTEM], [BTN_CLOSE]],
    resize_keyboard=True,
    is_persistent=True,
)


def load_registry() -> dict:
    if REGISTRY_FILE.exists():
        try:
            return json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_registry(data: dict) -> None:
    REGISTRY_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def is_admin(update: Update) -> bool:
    return update.effective_user and update.effective_user.id in ADMIN_IDS


def service_status(name: str) -> str:
    result = subprocess.run(
        ["systemctl", "is-active", f"bot@{name}"],
        capture_output=True, text=True
    )
    st = result.stdout.strip()
    if st == "inactive" and name == "shop":
        # Check rp-shop.service compatibility
        res2 = subprocess.run(["systemctl", "is-active", "rp-shop.service"], capture_output=True, text=True)
        if res2.stdout.strip() == "active":
            return "active"
    return st


def setup_tunnel_service(name: str) -> None:
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(
        ["systemctl", "enable", "--now", f"tunnel@{name}"],
        check=True, capture_output=True, text=True
    )


def get_next_available_port() -> int:
    used_ports = {5000}
    if INSTANCES_DIR.exists():
        for d in INSTANCES_DIR.iterdir():
            if d.is_dir():
                env_f = d / ".env"
                if env_f.exists():
                    try:
                        for line in env_f.read_text(encoding="utf-8").splitlines():
                            line = line.strip()
                            if line.startswith("PORT=") or line.startswith("WEBAPP_PORT="):
                                val = line.split("=")[1].strip()
                                used_ports.add(int(val))
                    except Exception:
                        pass
    port = 5000
    while port in used_ports:
        port += 1
    return port


def deploy_new_instance(name: str, env_source: Path) -> str:
    instance_dir = INSTANCES_DIR / name
    if instance_dir.exists():
        DONE_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(str(env_source), str(DONE_DIR / env_source.name))
        return f"❌ اسم «{name}» از قبل وجود داره، رد شد."
    if not TEMPLATE_DIR.exists():
        DONE_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(str(env_source), str(DONE_DIR / f"{env_source.name}.failed"))
        return "❌ پوشه تمپلیت (template) وجود ندارد!"
    try:
        shutil.copytree(TEMPLATE_DIR, instance_dir)
        assigned_port = get_next_available_port()

        # Read env_source and ensure unique port
        env_content = env_source.read_text(encoding="utf-8")
        if "PORT=" not in env_content and "WEBAPP_PORT=" not in env_content:
            env_content += f"\nPORT={assigned_port}\nWEBAPP_PORT={assigned_port}\n"
        (instance_dir / ".env").write_text(env_content, encoding="utf-8")

        # Symlink venv if not copied
        venv_path = instance_dir / "venv"
        if not venv_path.exists() and (BASE_DIR / "shop" / "venv").exists():
            subprocess.run(["ln", "-s", str(BASE_DIR / "shop" / "venv"), str(venv_path)])

        subprocess.run(
            ["systemctl", "enable", "--now", f"bot@{name}"],
            check=True, capture_output=True, text=True
        )
        setup_tunnel_service(name)
        registry = load_registry()
        registry[name] = {"created": True, "port": assigned_port}
        save_registry(registry)

        DONE_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(str(env_source), str(DONE_DIR / env_source.name))
        return f"✅ بات «{name}» روی پورت {assigned_port} ساخته، سرویس‌دهی و با تانل کلادفلیر استارت شد."
    except subprocess.CalledProcessError as e:
        DONE_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(str(env_source), str(DONE_DIR / f"{env_source.name}.failed"))
        return f"❌ خطا موقع استارت «{name}»:\n{e.stderr}"
    except Exception as e:
        DONE_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(str(env_source), str(DONE_DIR / f"{env_source.name}.failed"))
        return f"❌ خطا موقع ساخت «{name}»:\n{e}"


def delete_instance(name: str) -> str:
    if name in SYSTEM_DIRS:
        return f"❌ اجازه حذف سرویس سیستمی «{name}» را ندارید!"
    instance_dir = INSTANCES_DIR / name
    try:
        subprocess.run(["systemctl", "stop", f"bot@{name}"], capture_output=True, text=True)
        subprocess.run(["systemctl", "disable", f"bot@{name}"], capture_output=True, text=True)
        subprocess.run(["systemctl", "stop", f"tunnel@{name}"], capture_output=True, text=True)
        subprocess.run(["systemctl", "disable", f"tunnel@{name}"], capture_output=True, text=True)
        subprocess.run(["systemctl", "stop", f"{name}-tunnel"], capture_output=True, text=True)
        subprocess.run(["systemctl", "disable", f"{name}-tunnel"], capture_output=True, text=True)
        subprocess.run(["rm", "-f", f"/etc/systemd/system/{name}-tunnel.service"], capture_output=True, text=True)

        if instance_dir.exists():
            shutil.rmtree(instance_dir)
        registry = load_registry()
        registry.pop(name, None)
        save_registry(registry)
        return f"🗑 بات «{name}» کامل حذف شد (سرویس و تانل متوقف، فایل‌ها پاک شدن)."
    except Exception as e:
        return f"❌ خطا موقع حذف «{name}»:\n{e}"


def build_list_keyboard() -> InlineKeyboardMarkup:
    rows = []
    if INSTANCES_DIR.exists():
        for d in sorted(INSTANCES_DIR.iterdir()):
            if not d.is_dir() or d.name in SYSTEM_DIRS:
                continue
            status = service_status(d.name)
            icon = "🟢" if status == "active" else "🔴"
            rows.append([
                InlineKeyboardButton(f"{icon} {d.name}", callback_data=f"noop:{d.name}"),
                InlineKeyboardButton("▶️", callback_data=f"on:{d.name}"),
                InlineKeyboardButton("⏸️", callback_data=f"off:{d.name}"),
                InlineKeyboardButton("🔁", callback_data=f"restart:{d.name}"),
                InlineKeyboardButton("📄", callback_data=f"export:{d.name}"),
                InlineKeyboardButton("🗑", callback_data=f"delete:{d.name}"),
            ])
    return InlineKeyboardMarkup(rows)


async def send_list(update_or_query, edit: bool = False) -> None:
    kb = build_list_keyboard()
    if not kb.inline_keyboard:
        text = "هیچ باتی هنوز ساخته نشده."
        if edit:
            await update_or_query.edit_message_text(text)
        else:
            await update_or_query.message.reply_text(text)
        return
    text = "وضعیت بات‌ها (▶️ روشن / ⏸️ خاموش / 🔁 ری‌استارت / 📄 فایل متنی):"
    if edit:
        await update_or_query.edit_message_text(text, reply_markup=kb)
    else:
        await update_or_query.message.reply_text(text, reply_markup=kb)


async def scan_incoming(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not INCOMING_DIR.exists():
        return
    for env_file in INCOMING_DIR.glob("*.env"):
        name = env_file.stem
        msg = deploy_new_instance(name, env_file)
        logger.info(msg)
        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_message(chat_id=admin_id, text=msg, reply_markup=MAIN_KEYBOARD)
            except Exception:
                pass


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        return
    await update.message.reply_text("پنل کنترل بات‌ها آماده‌ست 👇", reply_markup=MAIN_KEYBOARD)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        return
    text = update.message.text
    if text == BTN_LIST:
        await send_list(update)
    elif text == BTN_SCAN:
        await scan_incoming(context)
        await update.message.reply_text("اسکن انجام شد ✅", reply_markup=MAIN_KEYBOARD)
    elif text == BTN_EXPORT_SELF:
        await update.message.reply_text("در حال ساخت فایل...")
        await export_instance_file(update.message, "mother")
    elif text == BTN_CLOSE:
        await update.message.reply_text("کیبورد جمع شد.", reply_markup=ReplyKeyboardRemove())


async def export_instance_file(message, name: str) -> None:
    instance_dir = INSTANCES_DIR / name
    output_name = "ai_context_dump.txt"
    output_path = instance_dir / output_name

    packer = instance_dir / "ai_context_packer.py"
    if not packer.exists():
        await message.reply_text(f"❌ فایل packer در پوشه {name} یافت نشد.")
        return

    result = subprocess.run(
        [PYTHON_BIN, "ai_context_packer.py"],
        cwd=str(instance_dir),
        capture_output=True, text=True, timeout=120
    )

    if result.returncode != 0 or not output_path.exists():
        await message.reply_text(
            f"❌ ساخت فایل «{name}» شکست خورد:\n{result.stderr[-500:]}"
        )
        return

    with open(output_path, "rb") as f:
        await message.reply_document(
            document=f,
            filename=f"{name}_context.txt",
            caption=f"📄 فایل متنی کامل «{name}» (شامل .env)"
        )
    output_path.unlink(missing_ok=True)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query.from_user or query.from_user.id not in ADMIN_IDS:
        await query.answer("اجازه نداری.", show_alert=True)
        return

    action, _, name = query.data.partition(":")

    if action == "noop":
        await query.answer()
        return

    if action == "on":
        if name == "shop":
            subprocess.run(["systemctl", "start", "rp-shop.service"])
            subprocess.run(["systemctl", "start", "rp-shop-tunnel.service"])
        else:
            subprocess.run(["systemctl", "start", f"bot@{name}"])
            subprocess.run(["systemctl", "start", f"tunnel@{name}"])
        await query.answer(f"روشن شد: {name}")
    elif action == "off":
        if name == "shop":
            subprocess.run(["systemctl", "stop", "rp-shop.service"])
            subprocess.run(["systemctl", "stop", "rp-shop-tunnel.service"])
        else:
            subprocess.run(["systemctl", "stop", f"bot@{name}"])
            subprocess.run(["systemctl", "stop", f"tunnel@{name}"])
        await query.answer(f"خاموش شد: {name}")
    elif action == "restart":
        if name == "shop":
            subprocess.run(["systemctl", "restart", "rp-shop.service"])
            subprocess.run(["systemctl", "restart", "rp-shop-tunnel.service"])
        else:
            subprocess.run(["systemctl", "restart", f"bot@{name}"])
            subprocess.run(["systemctl", "restart", f"tunnel@{name}"])
        await query.answer(f"ری‌استارت شد: {name}")
    elif action == "export":
        await query.answer("در حال ساخت فایل...")
        await export_instance_file(query.message, name)
        return
    elif action == "delete":
        await query.answer()
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ بله، کامل حذف کن", callback_data=f"delconfirm:{name}"),
            InlineKeyboardButton("❌ نه، بی‌خیال", callback_data=f"delcancel:{name}"),
        ]])
        await query.edit_message_text(
            f"⚠️ مطمئنی می‌خوای بات «{name}» رو کامل حذف کنی؟\n"
            f"این کار سرویس و تانل رو متوقف می‌کنه و همه‌ی فایل‌هاش رو از سرور پاک می‌کنه. برگشت نداره!",
            reply_markup=kb
        )
        return
    elif action == "delconfirm":
        await query.answer("در حال حذف...")
        msg = delete_instance(name)
        await query.edit_message_text(msg)
        await send_list(query.message, edit=False)
        return
    elif action == "delcancel":
        await query.answer("لغو شد.")
        await send_list(query, edit=True)
        return

    await send_list(query, edit=True)


def main() -> None:
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.job_queue.run_repeating(scan_incoming, interval=15, first=10)
    app.run_polling()


if __name__ == "__main__":
    main()
