import os
import io
import logging
import re
import asyncio
import pandas as pd
import gc
import psutil
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes, CallbackQueryHandler
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager

# Logging Setup
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ============================================================
# ⚙️ CONFIGURATION SECTION
# ============================================================
# يتم قراءة الرمز من إعدادات الاستضافة (Environment Variables) للأمان
MY_BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_FALLBACK_TOKEN_HERE")
OTP_GROUP_ID = int(os.getenv("OTP_GROUP_ID", "-1001440662244"))
MAX_CONCURRENT_SESSIONS = 1 
# ============================================================

# Global State
bot_active = True
pending_checks = {} 
active_drivers = {} 
session_semaphore = asyncio.Semaphore(MAX_CONCURRENT_SESSIONS)

def clean_phone_number(phone_number):
    clean_number = "".join(filter(str.isdigit, str(phone_number)))
    if 10 <= len(clean_number) <= 15:
        return clean_number
    return None

def kill_chrome_processes():
    """تنظيف أي عمليات كروم عالقة في الخلفية لتوفير الذاكرة"""
    try:
        for proc in psutil.process_iter(['pid', 'name']):
            if 'chrome' in proc.info['name'].lower() or 'chromedriver' in proc.info['name'].lower():
                try:
                    proc.kill()
                except:
                    pass
    except Exception as e:
        logger.error(f"Error cleaning processes: {e}")

def setup_driver():
    # تنظيف الذاكرة قبل البدء
    kill_chrome_processes()
    gc.collect()
    
    chrome_options = Options()
    chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=800,600") # تقليل حجم النافذة لتوفير الذاكرة
    
    # إعدادات فائقة الخفة (Ultra-Light)
    chrome_options.add_argument("--disable-extensions")
    chrome_options.add_argument("--disable-application-cache")
    chrome_options.add_argument("--disable-infobars")
    chrome_options.add_argument("--no-first-run")
    chrome_options.add_argument("--no-default-browser-check")
    chrome_options.add_argument("--disable-browser-side-navigation")
    chrome_options.add_argument("--blink-settings=imagesEnabled=false") # منع تحميل الصور تماماً
    chrome_options.add_argument("--memory-pressure-off")
    chrome_options.add_argument("--disable-logging")
    chrome_options.add_argument("--log-level=3")
    
    try:
        # في بيئة Docker، نستخدم المسار المباشر لكروم
        chrome_options.binary_location = "/usr/bin/google-chrome-stable"
        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=chrome_options)
        driver.set_page_load_timeout(45)
        return driver
    except Exception as e:
        logger.error(f"Driver setup failed: {e}")
        return None

async def get_whatsapp_qr(owner_id, context: ContextTypes.DEFAULT_TYPE):
    if session_semaphore.locked():
        await context.bot.send_message(chat_id=owner_id, text="⏳ **البوت مشغول حالياً.** يرجى المحاولة بعد دقيقة.")
        return

    async with session_semaphore:
        driver = None
        try:
            driver = setup_driver()
            if not driver:
                await context.bot.send_message(chat_id=owner_id, text="❌ **خطأ في الذاكرة:** الاستضافة لا تسمح بتشغيل المتصفح حالياً. حاول مرة أخرى.")
                return
                
            driver.get("https://web.whatsapp.com/")
            await context.bot.send_message(chat_id=owner_id, text="🔄 **جاري التحميل...**")

            try:
                wait = WebDriverWait(driver, 40)
                qr_canvas = wait.until(EC.presence_of_element_located((By.TAG_NAME, "canvas")))
                qr_screenshot = qr_canvas.screenshot_as_png
                
                await context.bot.send_photo(
                    chat_id=owner_id,
                    photo=io.BytesIO(qr_screenshot),
                    caption="📸 **امسح الرمز الآن**",
                    parse_mode='Markdown'
                )
                
                for _ in range(10): 
                    await asyncio.sleep(10)
                    if driver.find_elements(By.ID, "pane-side") or driver.find_elements(By.XPATH, "//div[@contenteditable='true']"):
                        await context.bot.send_message(chat_id=owner_id, text="✅ **تم الدخول!**")
                        break
                else:
                    await context.bot.send_message(chat_id=owner_id, text="⚠️ **انتهت المهلة.**")

            except Exception as e:
                await context.bot.send_message(chat_id=owner_id, text="❌ **فشل التقاط الرمز.**")

        except Exception as e:
            logger.error(f"Automation Error: {e}")
        finally:
            if driver:
                try: driver.quit()
                except: pass
            kill_chrome_processes()
            gc.collect()

async def automate_whatsapp_login(phone_number, owner_id, context: ContextTypes.DEFAULT_TYPE):
    async with session_semaphore:
        driver = None
        try:
            if phone_number in active_drivers: return

            driver = setup_driver()
            if not driver:
                await context.bot.send_message(chat_id=owner_id, text=f"❌ **خطأ ذاكرة:** `{phone_number}`")
                return
                
            active_drivers[phone_number] = driver
            pending_checks[phone_number] = owner_id
            
            driver.get(f"https://web.whatsapp.com/desktop/proxy/login/?phone={phone_number}")
            await context.bot.send_message(chat_id=owner_id, text=f"🔄 **بدأ الفحص للرقم `{phone_number}`**")
            
            for _ in range(45): 
                if phone_number not in pending_checks: return
                await asyncio.sleep(5)
            
            await context.bot.send_message(chat_id=owner_id, text=f"⚠️ **انتهت المهلة:** `{phone_number}`")

        except Exception as e:
            logger.error(f"Automation Error: {e}")
        finally:
            if driver:
                try: driver.quit()
                except: pass
            active_drivers.pop(phone_number, None)
            pending_checks.pop(phone_number, None)
            kill_chrome_processes()
            gc.collect()

async def submit_otp_to_whatsapp(phone_number, otp_code, context: ContextTypes.DEFAULT_TYPE, owner_id):
    driver = active_drivers.get(phone_number)
    if not driver: return False
    try:
        actions = webdriver.ActionChains(driver)
        actions.send_keys(otp_code)
        actions.perform()
        await asyncio.sleep(5) 
        await context.bot.send_message(chat_id=owner_id, text=f"🎉 **تم الدخول للرقم `{phone_number}` بنجاح!**")
        return True
    except Exception as e:
        return False

def get_main_keyboard():
    status = "🟢 يعمل" if bot_active else "🔴 متوقف"
    keyboard = [
        [KeyboardButton(f"البوت الآن: {status}")],
        [KeyboardButton("📷 الحصول على رمز QR"), KeyboardButton("🛡️ دخول سريع")],
        [KeyboardButton("📂 دخول جماعي"), KeyboardButton("📊 التقارير")],
        [KeyboardButton("❓ طريقة الاستخدام")]
    ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🤖 **بوت أتمتة واتساب v5.6 (نسخة الاستضافات المحدودة)**", reply_markup=get_main_keyboard())

async def handle_bulk_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not bot_active: return
    file = await update.message.document.get_file()
    file_bytes = await file.download_as_bytearray()
    try:
        filename = update.message.document.file_name.lower()
        if filename.endswith(('.csv', '.xlsx')):
            df = pd.read_csv(io.BytesIO(file_bytes)) if filename.endswith('.csv') else pd.read_excel(io.BytesIO(file_bytes))
            numbers = df.iloc[:, 0].tolist()
        else:
            numbers = re.findall(r'\d{10,15}', file_bytes.decode('utf-8'))
        
        valid_numbers = [clean_phone_number(n) for n in numbers if clean_phone_number(n)]
        if not valid_numbers:
            await update.message.reply_text("❌ لا توجد أرقام صالحة.")
            return

        await update.message.reply_text(f"🚀 جاري معالجة {len(valid_numbers)} رقم (بالتسلسل البطيء لتجنب الحظر والضغط)...")
        for num in valid_numbers:
            if not bot_active: break
            await automate_whatsapp_login(num, update.effective_user.id, context)
            await asyncio.sleep(5) # انتظار أطول بين الأرقام لتفريغ الذاكرة
    except Exception as e:
        await update.message.reply_text(f"❌ خطأ: {e}")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global bot_active
    text = update.message.text
    if not text: return
    
    if "البوت الآن:" in text:
        bot_active = not bot_active
        await update.message.reply_text(f"📢 البوت الآن {'يعمل 🟢' if bot_active else 'متوقف 🔴'}", reply_markup=get_main_keyboard())
        return

    if update.message.chat.id == OTP_GROUP_ID:
        if not bot_active: return
        otp_match = re.search(r'\b\d{6}\b', text)
        if otp_match:
            otp = otp_match.group(0)
            for phone, owner_id in list(pending_checks.items()):
                if phone[-5:] in text:
                    if await submit_otp_to_whatsapp(phone, otp, context, owner_id):
                        pending_checks.pop(phone, None)
                    break
        return

    if not bot_active: return

    if text == "📷 الحصول على رمز QR":
        asyncio.create_task(get_whatsapp_qr(update.effective_user.id, context))
    elif text == "🛡️ دخول سريع":
        await update.message.reply_text("أرسل رقم الهاتف.")
    elif text == "📂 دخول جماعي":
        await update.message.reply_text("ارفع ملف الأرقام.")
    elif text == "📊 التقارير":
        await update.message.reply_text(f"📊 العمليات النشطة: {len(active_drivers)}")
    elif text == "❓ طريقة الاستخدام":
        await update.message.reply_text("1. QR Code\n2. Phone Login")
    else:
        num = clean_phone_number(text)
        if num: asyncio.create_task(automate_whatsapp_login(num, update.effective_user.id, context))

def main():
    application = Application.builder().token(MY_BOT_TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(MessageHandler(filters.Document.ALL, handle_bulk_file))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    logger.info("🚀 Bot v5.6 (Ultra-Light) is running...")
    application.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
