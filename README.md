Telegram New Bot — Farouk

بوت لمتابعة أخبار eFootball MOBILE من قنوات تيليغرام العامة، تنقيحها وإعادة صياغتها بالعربية بمساعدة Gemini، ثم إرسالها إلى قناتك أو وضع المنشورات المشكوك فيها للمراجعة قبل النشر.

المزايا

- متابعة قنوات eFootball المحددة داخل "bot.py".
- قراءة النصوص والصور والألبومات والفيديوهات والاستطلاعات.
- استخدام Gemini لتصنيف المنشورات:
  - "publish": خبر قابل للنشر.
  - "review": منشور يحتاج موافقة المسؤول.
  - "reject": محتوى غير مناسب أو مكرر.
- إعادة صياغة الأخبار بالعربية.
- مراجعة المنشورات عبر أزرار انشر وارفض.
- منع التكرار باستخدام بصمة النص والصورة.
- حفظ التقدم والإحصائيات في "state.json".
- إعادة المحاولة عند أخطاء الاتصال.

المتطلبات

- بوت Telegram من "BotFather" (https://t.me/BotFather).
- قناة Telegram مع صلاحية النشر للبوت.
- مفتاح Gemini API من "Google AI Studio" (https://aistudio.google.com/apikey).
- حساب GitHub لتشغيل البوت عبر Actions.

إعداد GitHub Secrets

اذهب إلى:

"Settings → Secrets and variables → Actions"

أضف الأسرار التالية:

Secret| الوصف
"BOT_TOKEN"| توكن بوت Telegram
"CHANNEL"| اسم القناة الهدف مثل "@your_channel"
"GEMINI_API_KEY"| مفتاح Gemini API
"ADMIN_CHAT_ID"| Telegram ID للمسؤول

لا تضع المفاتيح السرية داخل الكود.

إعدادات اختيارية

المتغير| الافتراضي| الوظيفة
"DRY_RUN"| false| اختبار دون نشر
"MAX_POSTS_PER_SOURCE"| 0| تحديد عدد المنشورات المعالجة لكل مصدر
"NO_FILTER"| false| تجاوز فلترة Gemini للاختبار
"BACKFILL"| false| إعادة فحص المنشورات السابقة ضمن نافذة المعالجة

ملفات المشروع

- "bot.py": الكود الرئيسي للبوت.
- "state.json": حفظ حالة البوت وسجل الأخبار.
- ".github/workflows/": إعدادات التشغيل الآلي عبر GitHub Actions.

التشغيل المحلي

تثبيت المكتبات:

pip install requests beautifulsoup4

بعد إعداد متغيرات البيئة المطلوبة:

python bot.py

ملاحظات

- البوت يقرأ قنوات Telegram العامة دون استخدام حساب شخصي.
- Gemini يساعد في تحرير وتصنيف الأخبار.
- المنشورات المشكوك فيها تنتظر موافقة المسؤول.
- لا تحذف "state.json" دون ضرورة، لأنه يحتوي على حالة المعالجة وسجل التكرار.
- راجع صلاحيات البوت إذا ظهرت أخطاء في Telegram.

---

Project: Farouk Telegram eFootball News Bot

Developer: Farouk MG

Repository: https://github.com/Farouk-mzg/Telegram-new-bot-farouk
