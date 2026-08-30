import asyncio
import logging
import os
import sqlite3
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

# --- سيرفر HTTP وهمي لإبقاء الخدمة نشطة على Render مجاناً ---
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running successfully!")

def run_web_server():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(('0.0.0.0', port), HealthCheckHandler)
    server.serve_forever()

# --- الإعدادات الأساسية ---
BOT_TOKEN = "8435695975:AAG4saWH9C849bh5GV_yikv2HXE8CGay-FA"
ADMIN_ID = 6495511481

# إعداد السجلات لمتابعة الأخطاء
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

# التخصصات المتاحة
SPECIALTIES = [
    "عمومي",
    "بيطري",
    "نفسي",
    "نساء وتوليد",
    "اذن انف وحنجرة",
    "باطنية",
    "اسنان",
    "اطفال",
    "جلدية",
]

# مراحل المحادثات (Conversation States)
PATIENT_LOCATION, PATIENT_DOCTOR_SELECT, PATIENT_WAITING = range(3)
DOC_NAME, DOC_SPECIALTY, DOC_PROOF = range(3, 6)


# --- إعداد قاعدة البيانات الدائمة (SQLite) ---
def init_db():
    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS doctors (
            id INTEGER PRIMARY KEY,
            name TEXT,
            specialty TEXT,
            status TEXT,
            patients_helped INTEGER DEFAULT 0
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS pending_doctors (
            id INTEGER PRIMARY KEY,
            name TEXT,
            specialty TEXT,
            status TEXT
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS blocked_users (
            id INTEGER PRIMARY KEY
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS patients (
            id INTEGER PRIMARY KEY
        )
    """)

    conn.commit()
    conn.close()


init_db()


# --- دوال مساعدة للتعامل مع قاعدة البيانات ---
def get_doctor(doc_id):
    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, name, specialty, status, patients_helped FROM doctors WHERE id = ?",
        (doc_id,),
    )
    row = cursor.fetchone()
    conn.close()
    if row:
        return {
            "id": row[0],
            "name": row[1],
            "specialty": row[2],
            "status": row[3],
            "patients_helped": row[4],
        }
    return None


def update_doctor_status(doc_id, status):
    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE doctors SET status = ? WHERE id = ?", (status, doc_id)
    )
    conn.commit()
    conn.close()


def increment_doctor_patients(doc_id):
    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE doctors SET patients_helped = patients_helped + 1 WHERE id = ?",
        (doc_id,),
    )
    conn.commit()
    conn.close()


def is_blocked(user_id):
    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id FROM blocked_users WHERE id = ?", (user_id,)
    )
    row = cursor.fetchone()
    conn.close()
    return row is not None


# --- البداية وأوامر التواصل ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    context.user_data["awaiting_admin_msg"] = False

    if is_blocked(user_id):
        await update.message.reply_text(
            "⛔ عذراً، تم حظر حسابك من استخدام هذا البوت بسبب مخالفة شروط الاستخدام."
        )
        return ConversationHandler.END

    keyboard = [
        [InlineKeyboardButton("مريض 🩺", callback_data="role_patient")],
        [InlineKeyboardButton("طبيب 👨‍⚕️", callback_data="role_doctor")],
        [
            InlineKeyboardButton(
                "💬 تواصل مع الإدارة", callback_data="contact_admin"
            )
        ],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    welcome_text = (
        "🏥 **أهلاً بك في بوت (طبيبي معي في البيت 🇸🇩)**\n\n"
        "خيارك الأول للتواصل المباشر مع نخبة من الأطباء والمتخصصين بمرونة وسهولة.\n\n"
        "يرجى تحديد صفك للمتابعة:"
    )
    await update.message.reply_text(
        welcome_text, reply_markup=reply_markup, parse_mode="Markdown"
    )
    async def contact_admin_start(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    if query:
        await query.answer()
        message_func = query.message.reply_text
    else:
        message_func = update.message.reply_text

    user_id = update.effective_user.id
    if is_blocked(user_id):
        await message_func("⛔ عذراً، حسابك محظور من الخدمة.")
        return

    context.user_data["awaiting_admin_msg"] = True
    await message_func(
        "✍️ **مرحباً بك في خدمة الدعم والإدارة**\n\n"
        "اكتب رسالتك أو استفسارك الآن في هذا الشات، وسيتم توجيهها فوراً إلى الأدمن للرد عليك.",
        parse_mode="Markdown",
    )


async def forward_to_admin_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    if context.user_data.get("awaiting_admin_msg"):
        user = update.effective_user
        user_message = update.message.text

        admin_text = (
            f"📥 **رسالة جديدة موجهة للإدارة:**\n\n"
            f"👤 **الاسم:** {user.full_name}\n"
            f"🔗 **المعرف:** @{user.username or 'لا يوجد'}\n"
            f"🆔 **ID:** `{user.id}`\n\n"
            f"💬 **الرسالة:**\n{user_message}"
        )

        try:
            await context.bot.send_message(
                chat_id=ADMIN_ID, text=admin_text, parse_mode="Markdown"
            )
            context.user_data["awaiting_admin_msg"] = False
            await update.message.reply_text(
                "✅ تم إرسال رسالتك للإدارة بنجاح. سنقوم بالرد عليك في أقرب وقت ممكن!"
            )
        except Exception:
            await update.message.reply_text(
                "❌ حدث خطأ أثناء إرسال الرسالة، يرجى المحاولة لاحقاً."
            )


# --- أوامر السلطة للآدمن (الحظر والفك والبث) ---
async def ban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    if not context.args:
        await update.message.reply_text(
            "⚠️ يرجى كتابة الـ ID الخاص بالمستخدم بعد الأمر.\nمثال: `/ban 123456789`",
            parse_mode="Markdown",
        )
        return

    try:
        user_to_ban = int(context.args[0])
        conn = sqlite3.connect("bot_database.db")
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO blocked_users (id) VALUES (?)",
            (user_to_ban,),
        )
        cursor.execute("DELETE FROM doctors WHERE id = ?", (user_to_ban,))
        cursor.execute("DELETE FROM patients WHERE id = ?", (user_to_ban,))
        conn.commit()
        conn.close()

        await update.message.reply_text(
            f"✅ تم حظر المستخدم `{user_to_ban}` وحذفه من النظام بنجاح.",
            parse_mode="Markdown",
        )
        try:
            await context.bot.send_message(
                chat_id=user_to_ban,
                text="⛔ تم حظر حسابك من استخدام البوت من قبل الإدارة.",
            )
        except Exception:
            pass
    except ValueError:
        await update.message.reply_text("❌ الـ ID يجب أن يكون أرقاماً فقط.")


async def unban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    if not context.args:
        await update.message.reply_text(
            "⚠️ يرجى كتابة الـ ID الخاص بالمستخدم بعد الأمر.\nمثال: `/unban 123456789`",
            parse_mode="Markdown",
        )
        return

    try:
        user_to_unban = int(context.args[0])
        conn = sqlite3.connect("bot_database.db")
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM blocked_users WHERE id = ?", (user_to_unban,)
        )
        conn.commit()
        conn.close()
        await update.message.reply_text(
            f"✅ تم فك الحظر عن المستخدم `{user_to_unban}` بنجاح.",
            parse_mode="Markdown",
        )
    except ValueError:
        await update.message.reply_text("❌ الـ ID يجب أن يكون أرقاماً فقط.")


async def send_patients(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    message = " ".join(context.args)
    if not message:
        await update.message.reply_text("يرجى كتابة الرسالة بعد الأمر.")
        return

    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM patients")
    patients = cursor.fetchall()
    conn.close()

    count = 0
    for (patient_id,) in patients:
        if not is_blocked(patient_id):
            try:
                await context.bot.send_message(
                    chat_id=patient_id,
                    text=f"📢 **تنويه للمرضى:**\n\n{message}",
                    parse_mode="Markdown",
                )
                count += 1
            except Exception:
                pass
    await update.message.reply_text(f"تم إرسال الرسالة إلى {count} مريض بنجاح.")


async def send_doctors(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    message = " ".join(context.args)
    if not message:
        await update.message.reply_text("يرجى كتابة الرسالة بعد الأمر.")
        return

    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM doctors")
    doctors_list = cursor.fetchall()
    conn.close()

    count = 0
    for (doc_id,) in doctors_list:
        if not is_blocked(doc_id):
            try:
                await context.bot.send_message(
                    chat_id=doc_id,
                    text=f"📢 **تنويه للأطباء:**\n\n{message}",
                    parse_mode="Markdown",
                )
                count += 1
            except Exception:
                pass
    await update.message.reply_text(f"تم إرسال الرسالة إلى {count} طبيب بنجاح.")


async def send_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    message = " ".join(context.args)
    if not message:
        await update.message.reply_text("يرجى كتابة الرسالة بعد الأمر.")
        return

    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM patients UNION SELECT id FROM doctors")
    all_users = cursor.fetchall()
    conn.close()

    count = 0
    for (user_id,) in all_users:
        if not is_blocked(user_id):
            try:
                await context.bot.send_message(
                    chat_id=user_id,
                    text=f"📢 **إعلان عام:**\n\n{message}",
                    parse_mode="Markdown",
                )
                count += 1
            except Exception:
                pass
    await update.message.reply_text(
        f"تم إرسال الرسالة إلى {count} مستخدم بنجاح."
    )


# --- مسار المريض ---
async def patient_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    patient_id = query.from_user.id

    if is_blocked(patient_id):
        await query.edit_message_text("⛔ عذراً، حسابك محظور من الخدمة.")
        return ConversationHandler.END

    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR IGNORE INTO patients (id) VALUES (?)", (patient_id,)
    )
    conn.commit()
    conn.close()

    keyboard = [
        [InlineKeyboardButton("🇸🇩 داخل السودان", callback_data="loc_sudan")],
        [
            InlineKeyboardButton(
                "🌍 خارج السودان", callback_data="loc_outside"
            )
        ],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(
        "أهلاً بك عزيزي المريض 🌸\nيرجى تحديد مكان تواجدك الحالي:",
        reply_markup=reply_markup,
    )
    return PATIENT_LOCATION


async def patient_location_selected(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    location = query.data.replace("loc_", "")
    context.user_data["location"] = location

    warning_text = (
        "⚠️ **تنبيه هام:**\n"
        "يرجى العلم أنه لا يوجد أي فحص يتطلب عينات دم أو بول أو غيرها قبل إجراء هذه الاستشارة عبر البوت.\n\n"
        "إخلاء مسؤولية: الخدمات عبر البوت للاستشارات الإرشادية والطبية العامة فقط."
    )
    await query.message.reply_text(warning_text, parse_mode="Markdown")

    keyboard = [
        [InlineKeyboardButton(spec, callback_data=f"pspec_{spec}")]
        for spec in SPECIALTIES
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.message.reply_text(
        "اختر التخصص الطبي المناسب لحالتك:", reply_markup=reply_markup
    )
    return PATIENT_DOCTOR_SELECT
    async def patient_specialty_selected(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()
    specialty = query.data.replace("pspec_", "")

    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, name FROM doctors WHERE specialty = ? AND status = 'online'",
        (specialty,),
    )
    available_docs = cursor.fetchall()
    conn.close()

    available_docs = [doc for doc in available_docs if not is_blocked(doc[0])]

    if not available_docs:
        await query.edit_message_text(
            f"عذراً، لا يوجد أطباء متصلون حالياً في تخصص ({specialty}). يرجى المحاولة لاحقاً."
        )
        return ConversationHandler.END

    keyboard = []
    for doc_id, doc_name in available_docs:
        keyboard.append([
            InlineKeyboardButton(
                f"د. {doc_name}", callback_data=f"select_doc_{doc_id}"
            )
        ])

    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(
        "اختر الطبيب الذي ترغب في إجراء الجلسة معه:",
        reply_markup=reply_markup,
    )
    return PATIENT_DOCTOR_SELECT


async def patient_doctor_selected(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    doc_id = int(query.data.replace("select_doc_", ""))
    patient_id = query.from_user.id

    doc = get_doctor(doc_id)
    if not doc or doc["status"] != "online":
        await query.edit_message_text(
            "عذراً، الطبيب غير متاح حالياً. يرجى اختيار طبيب آخر."
        )
        return PATIENT_DOCTOR_SELECT

    context.user_data["selected_doctor_id"] = doc_id
    update_doctor_status(doc_id, "busy_request")

    keyboard = [
        [
            InlineKeyboardButton(
                "✅ قبول الطلب", callback_data=f"doc_accept_{patient_id}"
            )
        ],
        [
            InlineKeyboardButton(
                "❌ اعتذار", callback_data=f"doc_reject_{patient_id}"
            )
        ],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await context.bot.send_message(
        chat_id=doc_id,
        text=(
            f"🔔 **طلب استشارة جديد!**\nلديك طلب جلسة جديد من المريض (ID: `{patient_id}`).\nهل ترغب في قبول الطلب؟\n*(أمامك 5 دقائق للرد)*"
        ),
        reply_markup=reply_markup,
        parse_mode="Markdown",
    )

    await query.edit_message_text(
        "تم إرسال طلبك للطبيب، يرجى الانتظار (تلقي الرد خلال 5 دقائق)..."
    )

    timer_task = asyncio.create_task(
        auto_cancel_request_timer(context, patient_id, doc_id)
    )
    context.user_data["timer_task"] = timer_task

    return PATIENT_WAITING


async def auto_cancel_request_timer(
    context: ContextTypes.DEFAULT_TYPE, patient_id: int, doc_id: int
):
    await asyncio.sleep(300)
    doc = get_doctor(doc_id)
    if doc and doc["status"] == "busy_request":
        update_doctor_status(doc_id, "online")
        try:
            await context.bot.send_message(
                chat_id=patient_id,
                text=(
                    "⏱ انتهت مهلة انتظار الرد. الطبيب لم يقم بالرد حالياً، يمكنك اختيار طبيب آخر عبر إرسال /start."
                ),
            )
            await context.bot.send_message(
                chat_id=doc_id,
                text="⚠️ تم إلغاء الطلب لعدم ردك خلال 5 دقائق.",
            )
        except Exception:
            pass


async def doctor_response_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    data = query.data
    doc_id = query.from_user.id

    if data.startswith("doc_accept_"):
        patient_id = int(data.replace("doc_accept_", ""))
        update_doctor_status(doc_id, "busy")
        increment_doctor_patients(doc_id)

        location = context.user_data.get("location", "sudan")
        if location == "sudan":
            payment_info = (
                "💰 **تفاصيل الدفع (داخل السودان):**\n"
                "• المبلغ المطلوب: **27,000** جنيه سوداني\n"
                "• تطبيق: **بنكك (Bankak)**\n"
                "• رقم الحساب: `3002026`\n"
                "• اسم الحساب: إبراهيم محمد إبراهيم بابكر"
            )
        else:
            payment_info = (
                "💰 **تفاصيل الدفع (خارج السودان - Binance):**\n"
                "• المبلغ: ما يعادل قيمة الاستشارة\n"
                "• Binance ID: `1005478301`\n"
                "• الاسم: Hima"
            )

        await context.bot.send_message(
            chat_id=patient_id,
            text=(
                f"✅ **وافق الطبيب على استقبال طلبك!**\n\nيرجى تحويل المبلغ ثم إرسال صورة الإشعار هنا:\n\n{payment_info}"
            ),
            parse_mode="Markdown",
        )
        await query.edit_message_text(
            "✅ تم قبول الجلسة بنجاح. أنت الآن في الجلسة مع المريض."
        )

    elif data.startswith("doc_reject_"):
        patient_id = int(data.replace("doc_reject_", ""))
        update_doctor_status(doc_id, "online")

        await context.bot.send_message(
            chat_id=patient_id,
            text=(
                "❌ اعتذر الطبيب عن استقبال الاستشارة حالياً. يرجى اختيار طبيب آخر عبر إرسال /start."
            ),
        )
        await query.edit_message_text("❌ تم الاعتذار عن الطلب.")


# --- مسار الطبيب والتسجيل ---
async def doctor_entry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    doc_id = query.from_user.id
    if is_blocked(doc_id):
        await query.edit_message_text("⛔ عذراً، حسابك محظور من الخدمة.")
        return ConversationHandler.END

    doc = get_doctor(doc_id)
    if doc:
        status = doc["status"]
        patients_count = doc["patients_helped"]
        keyboard = [
            [
                InlineKeyboardButton(
                    "🟢 متصل (استقبال الطلبات)", callback_data="status_online"
                )
            ],
            [
                InlineKeyboardButton(
                    "🔴 غير متصل", callback_data="status_offline"
                )
            ],
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        status_text = (
            "متصل 🟢"
            if status == "online"
            else ("مشغول 🟡" if "busy" in status else "غير متصل 🔴")
        )

        await query.message.reply_text(
            f"أهلاً بك دكتور/ة 👋\n"
            f"حالتك الحالية: **{status_text}**\n"
            f"🌟 **عدد المرضى الذين ساعدتهم حتى الآن:** `{patients_count}` مريض.\n\n"
            "يمكنك التحكم بحالتك:",
            reply_markup=reply_markup,
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id FROM pending_doctors WHERE id = ?", (doc_id,)
    )
    is_pending = cursor.fetchone() is not None
    conn.close()

    if is_pending:
        await query.edit_message_text(
            "⏳ طلب تسجيلك قيد المراجعة من قبل الإدارة. ستتم تفعيل حسابك قريباً."
        )
        return ConversationHandler.END

    keyboard = [[
        InlineKeyboardButton(
            "📝 بدء التسجيل كطبيب جديد", callback_data="start_doc_reg"
        )
    ]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(
        "أهلاً وسهلاً بك دكتور/ة 🩺\n"
        "يسعدنا انضمامك لشبكتنا الطبية في بوت (طبيبي معي في البيت 🇸🇩).\n\n"
        "يرجى الضغط أدناه لبدء التسجيل:",
        reply_markup=reply_markup,
    )
    return ConversationHandler.END


async def trigger_doc_registration(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()
    await query.message.reply_text(
        "يرجى إدخال اسمك الثلاثي والدرجة العلمية (مثال: د. أحمد محمد - أخصائي باطنية):"
    )
    return DOC_NAME


async def doc_name_received(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    context.user_data["doc_name"] = update.message.text
    keyboard = [
        [InlineKeyboardButton(spec, callback_data=f"dspec_{spec}")]
        for spec in SPECIALTIES
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(
        "اختر تخصصك الطبي الأساسي:", reply_markup=reply_markup
    )
    return DOC_SPECIALTY


async def doc_specialty_received(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()
    context.user_data["doc_specialty"] = query.data.replace("dspec_", "")
    await query.edit_message_text(
        "يرجى إرسال صورة إثبات الشخصية / المؤهل الطبي أو الترخيص لمراجعتها من قبل الإدارة:"
    )
    return DOC_PROOF


async def doc_proof_received(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    doc_id = update.effective_user.id
    name = context.user_data.get("doc_name")
    specialty = context.user_data.get("doc_specialty")
    photo_file_id = update.message.photo[-1].file_id

    conn = sqlite3.connect("bot_database.db")
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR REPLACE INTO pending_doctors (id, name, specialty, status) VALUES (?, ?, ?, ?)",
        (doc_id, name, specialty, "pending"),
    )
    conn.commit()
    conn.close()

    keyboard = [
        [
            InlineKeyboardButton(
                "✅ قبول الطبيب", callback_data=f"admin_approve_doc_{doc_id}"
            )
        ],
        [
            InlineKeyboardButton(
                "❌ رفض الطلب", callback_data=f"admin_reject_doc_{doc_id}"
            )
        ],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    admin_text = (
        f"🩺 **طلب تسجيل طبيب جديد:**\n\n"
        f"👤 **الاسم:** {name}\n"
        f"🔬 **التخصص:** {specialty}\n"
        f"🆔 **ID:** `{doc_id}`"
    )

    await context.bot.send_photo(
        chat_id=ADMIN_ID,
        photo=photo_file_id,
        caption=admin_text,
        reply_markup=reply_markup,
        parse_mode="Markdown",
    )

    await update.message.reply_text(
        "✅ تم إرسال بياناتك وإثبات الشخصية للإدارة بنجاح. سيتم إشعارك فور مراجعة الطلب والموافقة عليه."
    )
    return ConversationHandler.END


async def admin_doctor_decision(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data.startswith("admin_approve_doc_"):
        doc_id = int(data.replace("admin_approve_doc_", ""))

        conn = sqlite3.connect("bot_database.db")
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name, specialty FROM pending_doctors WHERE id = ?", (doc_id,)
        )
        row = cursor.fetchone()

        if row:
            name, specialty = row
            cursor.execute(
                "INSERT OR REPLACE INTO doctors (id, name, specialty, status, patients_helped) VALUES (?, ?, ?, ?, 0)",
                (doc_id, name, specialty, "offline"),
            )
            cursor.execute(
                "DELETE FROM pending_doctors WHERE id = ?", (doc_id,)
            )
            conn.commit()

            await context.bot.send_message(
                chat_id=doc_id,
                text=(
                    "🎉 **تهانينا!**\nتم قبول طلب انضمامك للشبكة الطبية بنجاح. يمكنك الآن البدء باستخدام البوت وتغيير حالتك إلى (متصل) عبر إرسال /start."
                ),
                parse_mode="Markdown",
            )
            await query.edit_message_caption(
                caption=f"{query.message.caption}\n\n✅ **تمت الموافقة من قبل الإدارة.**"
            )
        conn.close()

    elif data.startswith("admin_reject_doc_"):
        doc_id = int(data.replace("admin_reject_doc_", ""))

        conn = sqlite3.connect("bot_database.db")
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM pending_doctors WHERE id = ?", (doc_id,)
        )
        conn.commit()
        conn.close()

        await context.bot.send_message(
            chat_id=doc_id,
            text=(
                "❌ عذراً، تم رفض طلب تسجيلك كطبيب من قبل الإدارة. لمزيد من التفاصيل يمكنك التواصل مع الدعم."
            ),
        )
        await query.edit_message_caption(
            caption=f"{query.message.caption}\n\n❌ **تم رفض الطلب.**"
        )


async def doctor_status_change(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    doc_id = query.from_user.id
    new_status = (
        "online" if query.data == "status_online" else "offline"
    )

    update_doctor_status(doc_id, new_status)
    status_text = "متصل 🟢 (جاهز لاستقبال الطلبات)" if new_status == "online" else "غير متصل 🔴"
    await query.edit_message_text(f"تم تغيير حالتك بنجاح إلى: **{status_text}**", parse_mode="Markdown")


# --- دالة التشغيل الرئيسية Main ---
def main():
    # تشغيل السيرفر الوهمي على thread منفصل لتلبية طلبات HTTP الخاصة بـ Render
    threading.Thread(target=run_web_server, daemon=True).start()

    app = ApplicationBuilder().token(BOT_TOKEN).build()

    # محادثة المريض
    patient_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(patient_start, pattern="^role_patient$")
        ],
        states={
            PATIENT_LOCATION: [
                CallbackQueryHandler(
                    patient_location_selected, pattern="^loc_"
                )
            ],
            PATIENT_DOCTOR_SELECT: [
                CallbackQueryHandler(
                    patient_specialty_selected, pattern="^pspec_"
                ),
                CallbackQueryHandler(
                    patient_doctor_selected, pattern="^select_doc_"
                ),
            ],
            PATIENT_WAITING: [],
        },
        fallbacks=[CommandHandler("start", start)],
    )

    # محادثة تسجيل الطبيب
    doc_reg_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(
                trigger_doc_registration, pattern="^start_doc_reg$"
            )
        ],
        states={
            DOC_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, doc_name_received)
            ],
            DOC_SPECIALTY: [
                CallbackQueryHandler(
                    doc_specialty_received, pattern="^dspec_"
                )
            ],
            DOC_PROOF: [MessageHandler(filters.PHOTO, doc_proof_received)],
        },
        fallbacks=[CommandHandler("start", start)],
    )

    # إضافة المعالجات (Handlers)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("ban", ban_user))
    app.add_handler(CommandHandler("unban", unban_user))
    app.add_handler(CommandHandler("sendpatients", send_patients))
    app.add_handler(CommandHandler("senddoctors", send_doctors))
    app.add_handler(CommandHandler("sendall", send_all))

    app.add_handler(patient_conv)
    app.add_handler(doc_reg_conv)

    app.add_handler(
        CallbackQueryHandler(doctor_entry, pattern="^role_doctor$")
    )
    app.add_handler(
        CallbackQueryHandler(contact_admin_start, pattern="^contact_admin$")
    )
    app.add_handler(
        CallbackQueryHandler(doctor_response_handler, pattern="^doc_")
    )
    app.add_handler(
        CallbackQueryHandler(admin_doctor_decision, pattern="^admin_")
    )
    app.add_handler(
        CallbackQueryHandler(doctor_status_change, pattern="^status_")
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND, forward_to_admin_handler
        )
    )

    print("🚀 البوت يعمل الآن بنجاح...")
    app.run_polling()


if __name__ == "__main__":
    main()
    
