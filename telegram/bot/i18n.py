"""Bilingual strings (English / Arabic). Every user-facing text of the bot lives here."""

STRINGS: dict[str, dict[str, str]] = {
    # Welcome, linking, access ------------------------------------------------------------------------
    "welcome": {"en": "👋 Hi {name}!\n\n<b>Rasd</b> finds businesses that need what you sell, with their phone, "
                      "WhatsApp and email.\n\nWhat would you like to do?",
                "ar": "👋 أهلًا {name}!\n\n<b>رصد</b> يجد لك الشركات التي تحتاج إلى خدمتك، مع أرقام هواتفها "
                      "وواتسابها وبريدها الإلكتروني.\n\nماذا تريد أن تفعل؟"},
    "welcome_tip": {"en": "💡 Tip: just type what you are looking for, e.g. <i>dental clinics in Riyadh</i>.",
                    "ar": "💡 نصيحة: اكتب ما تبحث عنه مباشرةً، مثل <i>عيادات أسنان في الرياض</i>."},
    "demo_banner": {"en": "🧪 Demo mode is on: demo searches use fictional data.",
                    "ar": "🧪 الوضع التجريبي مفعّل: يستخدم البحث التجريبي بيانات وهمية."},
    "not_linked": {
        "en": "👋 Welcome to <b>Rasd</b>!\n\nRasd finds ready clients for your business: companies that need "
              "your service, with their phone, WhatsApp and email.\n\n<b>Link your account in 3 steps:</b>\n"
              "1️⃣ Sign in to the dashboard (or create a free account).\n"
              "2️⃣ Open Settings → Telegram and press “Link Telegram”.\n"
              "3️⃣ Press “Open the bot” — or send the code here: <code>/link CODE</code>",
        "ar": "👋 أهلًا بك في <b>رصد</b>!\n\n"
              "يجد لك رصد عملاء جاهزين: شركات تحتاج إلى خدمتك، مع أرقام هواتفها وواتسابها وبريدها الإلكتروني.\n\n"
              "<b>اربط حسابك في 3 خطوات:</b>\n"
              "1️⃣ ادخل إلى لوحة التحكم (أو أنشئ حسابًا مجانيًا).\n"
              "2️⃣ افتح الإعدادات ← تيليجرام واضغط «ربط تيليجرام».\n"
              "3️⃣ اضغط «افتح البوت» — أو أرسل الرمز هنا: <code>/link الرمز</code>"},
    "not_linked_short": {"en": "🔒 Link your account first: send /start for the steps.",
                         "ar": "🔒 اربط حسابك أولًا: أرسل /start لعرض الخطوات."},
    "pending": {"en": "⏳ Your link request was received and is waiting for your workspace admin to approve it.\n"
                      "You will be able to use the bot as soon as it is approved.",
                "ar": "⏳ وصل طلب الربط وهو بانتظار موافقة مسؤول مساحة العمل.\nيمكنك استخدام البوت فور الموافقة عليه."},
    "linked": {"en": "✅ Your account is linked!", "ar": "✅ تم ربط حسابك!"},
    "link_usage": {"en": "Send the code from the dashboard like this: <code>/link CODE</code>",
                   "ar": "أرسل الرمز الموجود في لوحة التحكم هكذا: <code>/link الرمز</code>"},
    "link_failed": {"en": "⚠️ This code did not work: {msg}\nGenerate a new code in Settings → Telegram.",
                    "ar": "⚠️ لم يُقبل هذا الرمز: {msg}\nأنشئ رمزًا جديدًا من الإعدادات ← تيليجرام."},
    "backend_down": {"en": "⚠️ Rasd is unavailable right now. Please try again in a minute.",
                     "ar": "⚠️ رصد غير متاح الآن. حاول مرة أخرى بعد دقيقة."},
    "error": {"en": "⚠️ Something went wrong: {msg}", "ar": "⚠️ حدث خطأ: {msg}"},
    "error_generic": {"en": "⚠️ Something went wrong. Please try again.", "ar": "⚠️ حدث خطأ. حاول مرة أخرى."},
    "expired_button": {"en": "This button is no longer active. Send /start.",
                       "ar": "لم يعد هذا الزر يعمل. أرسل /start."},
    "btn_register": {"en": "📝 Create a free account", "ar": "📝 أنشئ حسابًا مجانيًا"},
    "btn_link_page": {"en": "🔗 Open Telegram settings", "ar": "🔗 افتح إعدادات تيليجرام"},

    # Main menu ---------------------------------------------------------------------------------------
    "btn_new": {"en": "🔎 New search", "ar": "🔎 بحث جديد"},
    "btn_mine": {"en": "📁 My searches", "ar": "📁 عمليات البحث"},
    "btn_top": {"en": "⭐ Best leads", "ar": "⭐ أفضل العملاء"},
    "btn_balance": {"en": "💳 My credits", "ar": "💳 رصيدي"},
    "btn_export": {"en": "📤 Export", "ar": "📤 تصدير"},
    "btn_settings": {"en": "⚙️ Settings", "ar": "⚙️ الإعدادات"},
    "btn_help": {"en": "❓ Help", "ar": "❓ مساعدة"},
    "btn_dashboard": {"en": "🌐 Open dashboard", "ar": "🌐 لوحة التحكم"},
    "menu": {"en": "🏠 Menu", "ar": "🏠 القائمة"},
    "back": {"en": "⬅️ Back", "ar": "⬅️ رجوع"},
    "cancel": {"en": "✖️ Cancel", "ar": "✖️ إلغاء"},
    "skip": {"en": "⏭ Skip", "ar": "⏭ تخطي"},
    # Telegram lays buttons out left-to-right in every language, so the arrows are not mirrored.
    "prev": {"en": "◀️", "ar": "◀️"},
    "next": {"en": "▶️", "ar": "▶️"},
    "on": {"en": "On", "ar": "مفعّل"},
    "off": {"en": "Off", "ar": "معطّل"},

    # Help & settings ---------------------------------------------------------------------------------
    "help": {
        "en": "❓ <b>How Rasd works</b>\n\n"
              "1️⃣ <b>Search</b>: type what you want (e.g. <i>restaurants in Dubai</i>) or press 🔎 New search.\n"
              "2️⃣ <b>Wait a few minutes</b>: we find businesses, collect their published contacts and analyse "
              "each one. You get a message when it is done.\n"
              "3️⃣ <b>Contact them</b>: open ⭐ Best leads, see why each one fits, and message them on WhatsApp "
              "with one tap.\n\n"
              "💳 1 credit = 1 new business with a phone, WhatsApp or email. Businesses you already have are "
              "free.\n\n"
              "<b>Commands</b>\n/start – menu\n/new – new search\n/campaigns – my searches\n/top – best leads\n"
              "/balance – my credits\n/lang – عربي / English\n/cancel – stop the current step\n\n"
              "Nothing is sent to businesses unless you send it or turn on automatic sending in the dashboard.",
        "ar": "❓ <b>كيف يعمل رصد</b>\n\n"
              "1️⃣ <b>ابحث</b>: اكتب ما تريده (مثل <i>مطاعم في دبي</i>) أو اضغط 🔎 بحث جديد.\n"
              "2️⃣ <b>انتظر بضع دقائق</b>: نجد الشركات ونجمع بيانات التواصل المنشورة ونحلل كل شركة، ويصلك إشعار عند "
              "الانتهاء.\n"
              "3️⃣ <b>تواصل معهم</b>: افتح ⭐ أفضل العملاء، واطّلع على سبب ملاءمة كل عميل، وراسله على واتساب بضغطة "
              "واحدة.\n\n"
              "💳 نقطة واحدة = شركة جديدة واحدة لديها هاتف أو واتساب أو بريد إلكتروني. الشركات الموجودة لديك من قبل "
              "مجانية.\n\n"
              "<b>الأوامر</b>\n"
              "/start – القائمة\n"
              "/new – بحث جديد\n"
              "/campaigns – عمليات البحث\n"
              "/top – أفضل العملاء\n"
              "/balance – رصيدي\n"
              "/lang – عربي / English\n"
              "/cancel – إلغاء الخطوة الحالية\n\n"
              "لا تُرسل أي رسالة إلى الشركات إلا بموافقتك أو بعد تفعيلك الإرسال التلقائي من لوحة التحكم.",
    },
    "settings": {"en": "⚙️ <b>Settings</b>\n\n👤 Account: {user}\n🎖 Role: {role}\n🌐 Language: English\n\n"
                       "Your profile, team and Telegram links are managed in the dashboard.",
                 "ar": "⚙️ <b>الإعدادات</b>\n\n👤 الحساب: {user}\n🎖 الدور: {role}\n🌐 اللغة: العربية\n\nتُدار بيانات "
                       "حسابك وفريقك وربط تيليجرام من لوحة التحكم."},
    "btn_lang": {"en": "🌐 العربية", "ar": "🌐 English"},
    "lang_set": {"en": "✅ Language: English", "ar": "✅ اللغة: العربية"},

    # New search wizard -------------------------------------------------------------------------------
    "ask_mode": {"en": "🔎 <b>New search</b>\n\nHow would you like to describe it?",
                 "ar": "🔎 <b>بحث جديد</b>\n\nكيف تريد وصف ما تبحث عنه؟"},
    "btn_free_text": {"en": "✍️ Type it in my words", "ar": "✍️ أكتبه بكلماتي"},
    "btn_steps": {"en": "📋 Step by step", "ar": "📋 خطوة بخطوة"},
    "ask_free_text": {"en": "✍️ Describe the businesses you want in one message.\n\nExamples:\n"
                            "• <i>dental clinics in Riyadh</i>\n• <i>real estate agencies in Cairo, 50 companies</i>",
                      "ar": "✍️ صف الشركات التي تريدها في رسالة واحدة.\n\nأمثلة:\n• <i>عيادات أسنان في الرياض</i>\n"
                            "• <i>شركات عقارات في القاهرة، 50 شركة</i>"},
    "parsing": {"en": "⏳ Understanding your request…", "ar": "⏳ جارٍ فهم طلبك…"},
    "step": {"en": "Step {n}/4", "ar": "الخطوة {n}/4"},
    "ask_country": {"en": "🌍 Which country?", "ar": "🌍 في أي دولة؟"},
    "ask_country_code": {"en": "Type the 2-letter country code (e.g. QA, KW, JO).",
                         "ar": "اكتب رمز الدولة من حرفين (مثل QA أو KW أو JO)."},
    "ask_city": {"en": "🏙 Which city in {country}?", "ar": "🏙 في أي مدينة في {country}؟"},
    "ask_custom_city": {"en": "Type the city name.", "ar": "اكتب اسم المدينة."},
    "whole_country": {"en": "🌍 Whole country", "ar": "🌍 الدولة كلها"},
    "all_cities": {"en": "All cities", "ar": "كل المدن"},
    "other_city": {"en": "✏️ Another city", "ar": "✏️ مدينة أخرى"},
    "other_country": {"en": "✏️ Another country", "ar": "✏️ دولة أخرى"},
    "ask_industry": {"en": "🏢 What kind of businesses?", "ar": "🏢 ما نوع الشركات؟"},
    "custom_industry": {"en": "✏️ Type it", "ar": "✏️ اكتبه"},
    "ask_custom_industry": {"en": "Type the type of business (e.g. <i>veterinary clinics</i>).",
                            "ar": "اكتب نوع النشاط (مثل <i>عيادات بيطرية</i>)."},
    "ask_count": {"en": "🎯 How many businesses should we look for?", "ar": "🎯 كم شركة تريد؟"},
    "custom": {"en": "✏️ Other", "ar": "✏️ عدد آخر"},
    "ask_custom_count": {"en": "Type a number between 1 and 500.", "ar": "اكتب عددًا من 1 إلى 500."},
    "summary": {"en": "📋 <b>Review your search</b>", "ar": "📋 <b>راجع البحث</b>"},
    "f_country": {"en": "🌍 Country", "ar": "🌍 الدولة"},
    "f_city": {"en": "🏙 City", "ar": "🏙 المدينة"},
    "f_industry": {"en": "🏢 Businesses", "ar": "🏢 النشاط"},
    "f_count": {"en": "🎯 Target", "ar": "🎯 العدد"},
    "f_ai": {"en": "🤖 Smart analysis", "ar": "🤖 التحليل الذكي"},
    "f_keywords": {"en": "🔑 Keywords", "ar": "🔑 كلمات البحث"},
    "count_value": {"en": "{n} businesses", "ar": "{n} شركة"},
    "credits_line": {"en": "💳 Up to <b>{max}</b> credits · Your balance: <b>{balance}</b>",
                     "ar": "💳 حتى <b>{max}</b> نقطة · رصيدك: <b>{balance}</b>"},
    "credits_rule": {"en": "You pay only for new businesses with a phone, WhatsApp or email.",
                     "ar": "تُخصم النقاط فقط عن الشركات الجديدة التي لديها هاتف أو واتساب أو بريد إلكتروني."},
    "credits_low": {"en": "⚠️ Your balance is lower than the target: the search stops when credits run out.",
                    "ar": "⚠️ رصيدك أقل من العدد المطلوب: سيتوقف البحث عند نفاد الرصيد."},
    "credits_zero": {"en": "⛔ You have no credits. Top up to start this search.",
                     "ar": "⛔ لا يوجد لديك رصيد. اشحن رصيدك لبدء هذا البحث."},
    "demo_search": {"en": "🧪 Demo search — fictional data, free.", "ar": "🧪 بحث تجريبي — بيانات وهمية ومجاني."},
    "no_sources": {"en": "⛔ Search is temporarily unavailable. Please try again later.",
                   "ar": "⛔ البحث غير متاح الآن. حاول مرة أخرى لاحقًا."},
    "btn_start": {"en": "🚀 Start search", "ar": "🚀 ابدأ البحث"},
    "btn_toggle_ai": {"en": "🤖 Smart analysis: {v}", "ar": "🤖 التحليل الذكي: {v}"},
    "btn_edit_place": {"en": "📍 Change place", "ar": "📍 غيّر المكان"},
    "btn_edit_industry": {"en": "🏢 Change type", "ar": "🏢 غيّر النشاط"},
    "btn_edit_count": {"en": "🎯 Change number", "ar": "🎯 غيّر العدد"},
    "btn_topup": {"en": "💳 Top up credits", "ar": "💳 اشحن رصيدك"},
    "started": {"en": "🚀 <b>Search started!</b> I will message you when it is done — usually a few minutes.",
                "ar": "🚀 <b>بدأ البحث!</b> سأراسلك فور انتهائه، وعادةً ما يستغرق بضع دقائق."},
    "cancelled_wizard": {"en": "Cancelled. Anything else?", "ar": "أُلغي البحث. هل تريد شيئًا آخر؟"},
    "need_credits": {"en": "💳 {msg}", "ar": "💳 {msg}"},
    "msg_no_credits": {"en": "You have no credits left. Top up to run a search.",
                       "ar": "نفد رصيدك. اشحنه لتشغيل بحث جديد."},
    "msg_trial_expired": {"en": "Your free trial has ended. Top up to continue.",
                          "ar": "انتهت تجربتك المجانية. اشحن رصيدك للمتابعة."},
    "msg_account_pending": {"en": "Your account is being reviewed. Your free credits start once it is approved.",
                            "ar": "حسابك قيد المراجعة، وسيُفعَّل رصيدك المجاني فور الموافقة عليه."},
    "msg_workspace_suspended": {"en": "This account is suspended. Please contact support.",
                                "ar": "هذا الحساب موقوف. يُرجى التواصل مع الدعم."},
    "msg_email_unverified": {"en": "Confirm your email (check your inbox) to activate your free credits.",
                             "ar": "أكّد بريدك الإلكتروني (تفقّد صندوق الوارد) لتفعيل رصيدك المجاني."},

    # Campaigns ---------------------------------------------------------------------------------------
    "campaigns_title": {"en": "📁 <b>My searches</b> ({total})", "ar": "📁 <b>عمليات البحث</b> ({total})"},
    "no_campaigns": {"en": "You have no searches yet. Press 🔎 New search or just type what you need.",
                     "ar": "لم تُجرِ أي بحث بعد. اضغط 🔎 بحث جديد أو اكتب ما تريده مباشرةً."},
    "c_place": {"en": "📍 {place}", "ar": "📍 {place}"},
    "c_status": {"en": "Status: <b>{status}</b>", "ar": "الحالة: <b>{status}</b>"},
    "c_found": {"en": "🔎 Found: {found} · ✅ Qualified: {qualified}",
                "ar": "🔎 عُثر على: {found} · ✅ المناسبون: {qualified}"},
    "c_contacts": {"en": "📞 With contact info: {n} · 🔥 High priority: {h}",
                   "ar": "📞 لديهم بيانات تواصل: {n} · 🔥 أولوية عالية: {h}"},
    "c_target": {"en": "🎯 Target: {n}", "ar": "🎯 المطلوب: {n}"},
    "c_note_credits": {"en": "💳 Stopped early: your credits ran out.", "ar": "💳 توقف مبكرًا: نفد الرصيد."},
    "c_note_time": {"en": "⏱ Stopped at the time limit.", "ar": "⏱ توقف عند الحد الأقصى للوقت."},
    "c_note_partial": {"en": "ℹ️ Some sources returned fewer results than usual.",
                       "ar": "ℹ️ أعادت بعض المصادر نتائج أقل من المعتاد."},
    "c_note_failed": {"en": "⚠️ The search could not finish. Press 🔁 Retry or try another city.",
                      "ar": "⚠️ لم يكتمل البحث. اضغط 🔁 إعادة أو جرّب مدينة أخرى."},
    "btn_progress": {"en": "🔄 Refresh", "ar": "🔄 تحديث"},
    "btn_pause": {"en": "⏸ Pause", "ar": "⏸ إيقاف مؤقت"},
    "btn_resume": {"en": "▶️ Resume", "ar": "▶️ استئناف"},
    "btn_stop": {"en": "⏹ Stop", "ar": "⏹ إيقاف"},
    "btn_results": {"en": "📋 All results", "ar": "📋 كل النتائج"},
    "btn_best": {"en": "⭐ Best leads", "ar": "⭐ أفضل العملاء"},
    "btn_xlsx": {"en": "📊 Excel", "ar": "📊 ملف Excel"},
    "btn_csv": {"en": "📄 CSV", "ar": "📄 ملف CSV"},
    "btn_retry": {"en": "🔁 Retry", "ar": "🔁 إعادة"},
    "btn_all_campaigns": {"en": "📁 All searches", "ar": "📁 كل عمليات البحث"},
    "done_action": {"en": "Done ✔", "ar": "تم ✔"},
    "updated": {"en": "Updated", "ar": "تم التحديث"},
    "export_caption": {"en": "📤 Your leads (opens in Excel)", "ar": "📤 عملاؤك (يُفتح الملف في Excel)"},

    # Repeating searches (recurring campaigns) ---------------------------------------------------------
    "btn_repeat_weekly": {"en": "🔁 Repeat weekly", "ar": "🔁 كرّرها أسبوعيًا"},
    # "Get more" from a finished search ---------------------------------------------------------------
    "btn_more": {"en": "➕ Get more", "ar": "➕ الحصول على المزيد"},
    "more_prompt": {"en": "How many more clients do you need? Each client delivered costs the usual credits.",
                    "ar": "كم عدد العملاء الإضافيين الذين تحتاجهم؟ يُخصم الرصيد المعتاد عن كل عميل يُسلَّم."},
    "more_started": {"en": "⏳ Your request for {n} more clients is being processed. You will be notified when "
                           "they are ready.",
                     "ar": "⏳ جارٍ تنفيذ طلبك للحصول على {n} عميل إضافي، وسيصلك إشعار فور جاهزيتهم."},
    "more_delivered": {"en": "✅ {n} more clients have been added.", "ar": "✅ تمت إضافة {n} عميل إضافي."},
    "more_no_credits": {"en": "Your balance is not sufficient for this number. Top up, then try again.",
                        "ar": "رصيدك غير كافٍ لهذا العدد. اشحن رصيدك ثم أعد المحاولة."},
    "btn_schedules": {"en": "🗓 Schedules", "ar": "🗓 جدولة"},
    "schedule_set": {"en": "🔁 This search now repeats every week. Credits are charged only for new clients "
                           "in each cycle.",
                     "ar": "🔁 سيتكرر هذا البحث كل أسبوع، وتُخصم الأرصدة على العملاء الجدد فقط في كل دورة."},
    "schedules_title": {"en": "🗓 <b>Repeating searches</b>", "ar": "🗓 <b>عمليات البحث المتكررة</b>"},
    "schedules_hint": {"en": "Each cycle brings only clients you do not have yet, and charges only for them.",
                       "ar": "كل دورة تجلب العملاء الذين ليسوا لديك فقط، ولا تُخصم الأرصدة إلا عليهم."},
    "no_schedules": {"en": "No repeating searches yet. Open a finished search and press “Repeat weekly”.",
                     "ar": "لا توجد عمليات بحث متكررة بعد. افتح بحثًا مكتملًا واضغط «كرّرها أسبوعيًا»."},
    "sched_active": {"en": "✅ Active", "ar": "✅ مفعّل"},
    "sched_paused": {"en": "⏸ Paused", "ar": "⏸ متوقف مؤقتًا"},
    "freq_weekly": {"en": "every week", "ar": "كل أسبوع"},
    "freq_monthly": {"en": "every month", "ar": "كل شهر"},
    "next_cycle": {"en": "next cycle {date}", "ar": "الدورة القادمة {date}"},
    "last_cycle": {"en": "last cycle: {n} new clients, {c} credits",
                   "ar": "آخر دورة: {n} من العملاء الجدد، {c} نقطة"},
    "sched_reason_credits": {"en": "credits ran out: top up, then resume",
                             "ar": "نفد الرصيد: اشحن ثم أعِد التفعيل"},
    "sched_reason_trial": {"en": "the free trial ended: top up, then resume",
                           "ar": "انتهت التجربة المجانية: اشحن ثم أعِد التفعيل"},
    "sched_reason_pending": {"en": "your account is being reviewed", "ar": "حسابك قيد المراجعة"},
    "sched_reason_suspended": {"en": "the workspace is suspended", "ar": "مساحة العمل موقوفة"},
    "sched_reason_no_sources": {"en": "search is not available right now", "ar": "البحث غير متاح الآن"},
    "sched_reason_manual": {"en": "stopped by you", "ar": "أوقفتَه بنفسك"},
    "btn_sched_stop": {"en": "⏸ Stop {i}", "ar": "⏸ أوقف {i}"},
    "btn_sched_resume": {"en": "▶️ Resume {i}", "ar": "▶️ أعِد تفعيل {i}"},
    "schedule_stopped": {"en": "⏸ Stopped. It will not repeat until you resume it.",
                         "ar": "⏸ أُوقف التكرار، ولن يعود حتى تُعيد تفعيله."},
    "schedule_resumed": {"en": "▶️ Reactivated.", "ar": "▶️ أُعيد التفعيل."},
    "sched_err_not_schedulable": {"en": "Demo searches and your own lists cannot repeat.",
                                  "ar": "لا يمكن تكرار البحث التجريبي ولا قوائمك الخاصة."},
    "sched_err_insufficient_credits": {"en": "Not enough credits. Top up first.",
                                       "ar": "رصيدك غير كافٍ. اشحن أولًا."},
    "sched_err_trial_expired": {"en": "Your free trial has ended. Top up first.",
                                "ar": "انتهت تجربتك المجانية. اشحن أولًا."},
    "sched_err_other": {"en": "The schedule could not be changed. Try again later.",
                        "ar": "تعذّر تغيير الجدولة. حاول مرة أخرى لاحقًا."},

    # Leads -------------------------------------------------------------------------------------------
    "leads_top": {"en": "⭐ <b>Best leads</b>", "ar": "⭐ <b>أفضل العملاء</b>"},
    "leads_all": {"en": "📋 <b>Results</b>", "ar": "📋 <b>النتائج</b>"},
    "leads_range": {"en": "{a}–{b} of {total}", "ar": "{a}–{b} من {total}"},
    "leads_pick": {"en": "Tap a number to open the lead.", "ar": "اضغط على الرقم لفتح صفحة العميل."},
    "no_leads": {"en": "No leads yet. Start a search and they will show up here.",
                 "ar": "لا يوجد عملاء بعد. ابدأ بحثًا وسيظهرون هنا."},
    "contacts_n": {"en": "📇 {n} contacts", "ar": "📇 {n} وسيلة تواصل"},
    "no_contact": {"en": "no contact yet", "ar": "لا توجد بيانات تواصل بعد"},
    "verified": {"en": "verified", "ar": "موثّق"},
    "l_score": {"en": "📈 Score: <b>{score}/100</b> · {priority}", "ar": "📈 التقييم: <b>{score}/100</b> · {priority}"},
    "l_why": {"en": "💡 <b>Why it fits</b>", "ar": "💡 <b>سبب الملاءمة</b>"},
    "l_summary": {"en": "📝 <b>About</b>", "ar": "📝 <b>نبذة</b>"},
    "l_contacts": {"en": "📞 <b>Contacts</b>", "ar": "📞 <b>التواصل</b>"},
    "l_no_contacts": {"en": "No published contacts found yet.", "ar": "لم نجد بيانات تواصل منشورة بعد."},
    "l_crm": {"en": "🏷 Status: <b>{status}</b>", "ar": "🏷 الحالة: <b>{status}</b>"},
    "l_note": {"en": "🗒 Last note: {note}", "ar": "🗒 آخر ملاحظة: {note}"},
    "l_suppressed": {"en": "🚫 On your do-not-contact list.", "ar": "🚫 في قائمة عدم التواصل."},
    "btn_whatsapp": {"en": "💬 WhatsApp", "ar": "💬 واتساب"},
    "btn_website": {"en": "🌐 Website", "ar": "🌐 الموقع"},
    "btn_open_whatsapp": {"en": "💬 Open WhatsApp chat", "ar": "💬 فتح محادثة واتساب"},
    "wa_ready": {"en": "💬 Recorded as contacted. Tap below to open the chat with <b>{name}</b>.",
                 "ar": "💬 سُجّل التواصل. اضغط أدناه لفتح المحادثة مع <b>{name}</b>."},
    "wa_blocked": {"en": "⛔ This lead is on your do-not-contact list.",
                   "ar": "⛔ هذا العميل في قائمة عدم التواصل."},
    "btn_status": {"en": "🏷 Change status", "ar": "🏷 غيّر الحالة"},
    "btn_note": {"en": "📝 Add note", "ar": "📝 أضف ملاحظة"},
    "btn_back_list": {"en": "⬅️ Back to list", "ar": "⬅️ العودة إلى القائمة"},
    "pick_status": {"en": "🏷 Choose the new status for <b>{name}</b>:", "ar": "🏷 اختر الحالة الجديدة لـ "
                                                                              "<b>{name}</b>:"},
    "status_saved": {"en": "Status saved ✔", "ar": "حُفظت الحالة ✔"},
    "ask_note": {"en": "📝 Send the note for <b>{name}</b>.", "ar": "📝 أرسل الملاحظة الخاصة بـ <b>{name}</b>."},
    "note_saved": {"en": "✅ Note saved.", "ar": "✅ حُفظت الملاحظة."},
    "export_pick": {"en": "📤 What would you like to export?", "ar": "📤 ماذا تريد أن تصدّر؟"},
    "btn_export_qualified_xlsx": {"en": "⭐ Qualified leads (Excel)", "ar": "⭐ العملاء المناسبون (Excel)"},
    "btn_export_qualified_csv": {"en": "⭐ Qualified leads (CSV)", "ar": "⭐ العملاء المناسبون (CSV)"},

    # Credits & top-up --------------------------------------------------------------------------------
    "bal_title": {"en": "💳 <b>My credits</b>", "ar": "💳 <b>رصيدي</b>"},
    "bal_value": {"en": "Balance: <b>{n}</b> credits", "ar": "الرصيد: <b>{n}</b> نقطة"},
    "bal_unlimited": {"en": "Balance: <b>unlimited</b>", "ar": "الرصيد: <b>غير محدود</b>"},
    "bal_trial": {"en": "🎁 Free trial: {days} days left", "ar": "🎁 التجربة المجانية: متبقٍ {days} يومًا"},
    "bal_trial_expired": {"en": "⛔ Your free trial has ended.", "ar": "⛔ انتهت تجربتك المجانية."},
    "bal_low": {"en": "⚠️ Your balance is running low.", "ar": "⚠️ رصيدك يقترب من النفاد."},
    "bal_pending": {"en": "⏳ Top-up requests under review: {n}", "ar": "⏳ طلبات شحن قيد المراجعة: {n}"},
    "bal_unverified": {"en": "📧 Confirm your email to activate your free credits.",
                       "ar": "📧 أكّد بريدك الإلكتروني لتفعيل رصيدك المجاني."},
    "bal_rule": {"en": "1 credit = 1 new business with a phone, WhatsApp or email.",
                 "ar": "نقطة واحدة = شركة جديدة لديها هاتف أو واتساب أو بريد إلكتروني."},
    "pick_package": {"en": "💳 <b>Choose a package</b>", "ar": "💳 <b>اختر الباقة</b>"},
    "package_btn": {"en": "{name} · {credits} credits · {price}",
                    "ar": "{name} · {credits} نقطة · {price}"},
    "pay_on_web": {"en": "💳 <b>{name}</b> — {credits} credits for <b>{price}</b>\n\n"
                         "Pay securely with PayPal (card or PayPal balance). The credits are added instantly.",
                   "ar": "💳 <b>{name}</b> — {credits} نقطة مقابل <b>{price}</b>\n\nادفع بأمان عبر PayPal (بالبطاقة "
                         "أو برصيد PayPal). تُضاف النقاط فورًا."},
    "pay_on_web_no_link": {"en": "Open 💳 Credits in the dashboard to pay.",
                           "ar": "افتح صفحة 💳 النقاط في لوحة التحكم للدفع."},
    "btn_pay_paypal": {"en": "💳 Pay with PayPal", "ar": "💳 ادفع عبر PayPal"},
    "no_packages": {"en": "No packages are available right now. Contact support from the dashboard.",
                    "ar": "لا توجد باقات متاحة الآن. تواصل مع الدعم من لوحة التحكم."},

    # Platform admin: signup review -------------------------------------------------------------------
    "btn_admin": {"en": "🛡 Admin: new accounts", "ar": "🛡 الإدارة: الحسابات الجديدة"},
    "admin_only": {"en": "🔒 Platform admins only.", "ar": "🔒 لمديري المنصة فقط."},
    "admin_home": {"en": "🛡 <b>New accounts</b>\n\n⏳ Waiting for review: <b>{pending}</b>\n"
                         "⚠️ Possible duplicates: <b>{suspicious}</b> ({suspicious_pending} waiting)\n"
                         "❌ Rejected: {rejected}\n👥 All users: {total} (+{new_7d} this week)",
                   "ar": "🛡 <b>الحسابات الجديدة</b>\n\n"
                         "⏳ بانتظار المراجعة: <b>{pending}</b>\n"
                         "⚠️ مشتبه بتكرارها: <b>{suspicious}</b> ({suspicious_pending} بانتظار المراجعة)\n"
                         "❌ مرفوضة: {rejected}\n"
                         "👥 كل المستخدمين: {total} (+{new_7d} هذا الأسبوع)"},
    "btn_pending": {"en": "⏳ Waiting ({n})", "ar": "⏳ بانتظار المراجعة ({n})"},
    "btn_suspects": {"en": "⚠️ Suspicious ({n})", "ar": "⚠️ المشتبه بها ({n})"},
    "btn_admin_web": {"en": "🌐 Users dashboard", "ar": "🌐 لوحة المستخدمين"},
    "list_pending": {"en": "⏳ <b>Waiting for review</b> ({total}). Pick an account:",
                     "ar": "⏳ <b>بانتظار المراجعة</b> ({total}). اختر حسابًا:"},
    "list_suspects": {"en": "⚠️ <b>Possible duplicate accounts</b> ({total}). Pick an account:",
                      "ar": "⚠️ <b>حسابات مشتبه بتكرارها</b> ({total}). اختر حسابًا:"},
    "list_empty": {"en": "✅ Nothing here right now.", "ar": "✅ لا يوجد شيء هنا الآن."},
    "user_card": {"en": "👤 <b>{name}</b>\n📧 {email}\n📱 {phone}\n🌍 Nationality: {nationality}\n"
                        "🏢 {company}\n🗓 Signed up: {created} · IP {ip}\n✉️ Email confirmed: {verified}\n"
                        "💳 Balance: {balance}\n\nStatus: {status}",
                  "ar": "👤 <b>{name}</b>\n📧 {email}\n📱 {phone}\n🌍 الجنسية: {nationality}\n🏢 {company}\n🗓 تاريخ "
                        "التسجيل: {created} · IP {ip}\n✉️ البريد مؤكَّد: {verified}\n💳 الرصيد: {balance}\n\nالحالة: "
                        "{status}"},
    "st_pending": {"en": "⏳ waiting for review", "ar": "⏳ بانتظار المراجعة"},
    "st_approved": {"en": "✅ approved", "ar": "✅ مقبول"},
    "st_rejected": {"en": "❌ rejected", "ar": "❌ مرفوض"},
    "reviewed_by": {"en": "by {who}", "ar": "بواسطة {who}"},
    "reject_reason_line": {"en": "Reason: {reason}", "ar": "السبب: {reason}"},
    "dups_title": {"en": "⚠️ <b>Shares traits with {n} other account(s):</b>",
                   "ar": "⚠️ <b>يشترك في بيانات مع {n} حساب آخر:</b>"},
    "dups_none": {"en": "✅ No other account shares its device, phone or email.",
                  "ar": "✅ لا يوجد حساب آخر يشترك معه في الجهاز أو الهاتف أو البريد."},
    "weak_only": {"en": "(weak evidence only: could be the same office, mobile network or phone model)",
                  "ar": "(دليل ضعيف فقط: قد يكون المكتب نفسه أو شبكة الجوال نفسها أو طراز الهاتف نفسه)"},
    "yes": {"en": "yes", "ar": "نعم"},
    "no": {"en": "no", "ar": "لا"},
    "btn_approve": {"en": "✅ Approve", "ar": "✅ قبول"},
    "btn_reject": {"en": "❌ Reject", "ar": "❌ رفض"},
    "btn_readmit": {"en": "♻️ Approve again", "ar": "♻️ قبول مرة أخرى"},
    "pick_reason": {"en": "❌ Why reject this account? The reason is emailed to the user.",
                    "ar": "❌ لماذا ترفض هذا الحساب؟ سيُرسل السبب إلى المستخدم بالبريد الإلكتروني."},
    "reason_dup": {"en": "👥 Duplicate account", "ar": "👥 حساب مكرر"},
    "reason_fake": {"en": "🚫 Fake or incomplete details", "ar": "🚫 بيانات وهمية أو ناقصة"},
    "reason_other": {"en": "✍️ Another reason (type it)", "ar": "✍️ سبب آخر (اكتبه)"},
    "type_reason": {"en": "✍️ Type the reason (at least 3 characters), or /cancel.",
                    "ar": "✍️ اكتب السبب (3 أحرف على الأقل)، أو /cancel."},
    "approved_ok": {"en": "✅ Approved. The user can start the free trial.", "ar": "✅ تم القبول. يمكن للمستخدم بدء "
                                                                                  "التجربة المجانية."},
    "rejected_ok": {"en": "❌ Rejected. The user can no longer sign in.", "ar": "❌ تم الرفض. لن يتمكن المستخدم من "
                                                                               "تسجيل الدخول."},
    "already_reviewed": {"en": "Someone already reviewed this account.", "ar": "سبقت مراجعة هذا الحساب."},
}

# Reasons shared with the user by email, so both languages at once.
REJECT_REASONS = {"dup": "Duplicate account / حساب مكرر", "fake": "Fake or incomplete details / بيانات وهمية أو ناقصة"}
SIGNALS = {"device": ("same browser", "نفس المتصفح"), "fingerprint": ("same device", "نفس الجهاز"),
           "phone": ("same phone", "نفس رقم الهاتف"), "email": ("same email (alias)", "نفس البريد بصيغة أخرى"),
           "ip": ("same IP", "نفس الـ IP")}

STATUS = {
    "draft": ("📝", "Draft", "مسودة"),
    "queued": ("⏳", "Starting", "جارٍ البدء"),
    "discovering": ("🔍", "Finding businesses", "جارٍ البحث عن الشركات"),
    "enriching": ("📇", "Collecting contacts", "جارٍ جمع بيانات التواصل"),
    "analyzing": ("🤖", "Analysing", "جارٍ التحليل"),
    "completed": ("✅", "Completed", "اكتمل"),
    "partially_completed": ("☑️", "Completed (partial)", "اكتمل جزئيًا"),
    "failed": ("❌", "Failed", "فشل"),
    "paused": ("⏸", "Paused", "متوقف مؤقتًا"),
    "cancelled": ("⏹", "Stopped", "أُوقف"),
}
RUNNING = ("queued", "discovering", "enriching", "analyzing")

CRM = {
    "new": ("🆕", "New", "جديد"),
    "reviewed": ("👀", "Reviewed", "تمت المراجعة"),
    "qualified": ("✅", "Qualified", "مناسب"),
    "ready_for_outreach": ("📣", "Ready to contact", "جاهز للتواصل"),
    "contacted": ("📞", "Contacted", "تم التواصل"),
    "replied": ("💬", "Replied", "ردّ العميل"),
    "meeting_scheduled": ("📅", "Meeting booked", "حُدّد موعد"),
    "won": ("🏆", "Won", "تم الفوز"),
    "lost": ("➖", "Lost", "خسارة"),
    "do_not_contact": ("🚫", "Do not contact", "عدم التواصل"),
}
PRIORITY = {"high": ("🔥", "High priority", "أولوية عالية"), "medium": ("🟡", "Medium priority", "أولوية متوسطة"),
            "low": ("⚪", "Low priority", "أولوية منخفضة")}
ROLES = {"owner": ("Owner", "المالك"), "admin": ("Admin", "مسؤول"), "analyst": ("Analyst", "محلل"),
         "viewer": ("Viewer", "مشاهد")}


def t(key: str, lang: str = "en", **kw: object) -> str:
    entry = STRINGS.get(key, {})
    text = entry.get(lang) or entry.get("en") or key
    return text.format(**kw) if kw else text


def label(table: dict[str, tuple], value: str | None, lang: str, emoji: bool = True) -> str:
    """Translated label from one of the (emoji, en, ar) tables; unknown values are shown readable."""
    row = table.get(value or "")
    if row is None:
        return (value or "—").replace("_", " ")
    text = row[2] if lang == "ar" else row[1]
    return f"{row[0]} {text}" if emoji else text


def role_label(role: str | None, lang: str) -> str:
    row = ROLES.get(role or "")
    return (row[1] if lang == "ar" else row[0]) if row else (role or "—")


def num(n: object) -> str:
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return "—"
