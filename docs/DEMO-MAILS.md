# Demo mails: accounts, writer styles and copy-paste texts

## Accounts and routing
| Account | Role | How its mail reaches the central inbox | Attribution (PER-1) |
|---|---|---|---|
| **Hackaton1001** | **Central inbox** (the system reads only this) | — | — |
| Hackaton2002 | Worker | sends **to 4004**, which auto-forwards to 1001 | `autoforward`, person = 2002, via = 4004 |
| Hackaton3003 | Worker, and forwarder for 5005 (also the main dev account) | sends **directly to 1001** | `direct` |
| Hackaton4004 | Worker, and forwarder for 2002 | sends **directly to 1001** | `direct` |
| Hackaton5005 | Worker | sends **to 3003**, which auto-forwards to 1001 | `autoforward`, person = 5005, via = 3003 |
| Hackaton6006 | Worker | sends **directly to 1001** | `direct` |

Gmail only forwards mail an account **receives**, never mail it sends itself. That's why 3003 and 4004 write their own mails straight to 1001.

## Writer styles (keep them consistent: this is the baseline)
One teammate writes as each worker, always in that worker's style. The texts below make the styles repeatable, so either paste them as they are or write new mails in the same style.

| Worker | Style |
|---|---|
| 2002 "נועה" | **Long, formal Hebrew.** Greeting "שלום רב," and sign-off "בברכה, נועה". Full sentences, 3–5 paragraphs, no emoji, almost no `!`. |
| 3003 "Dan" | **Short English, lower-case.** No greeting, 1–2 lines, signs "-d". |
| 4004 "سامي" | **Arabic with greetings.** "السلام عليكم ورحمة الله،" and "مع خالص التحية، سامي". Medium length, polite phrasing. |
| 5005 "אבי" | **Casual Hebrew with emoji.** "היי!" short lines, emoji, lots of `!`, no sign-off. |
| 6006 "Maya" | **Formal English, medium length.** "Hi team," a bulleted update and the signature "Best regards, Maya Cohen". |

The names are fictional. The operator types them in the People screen (PER-3).

## Seed mails (17:05–17:45, after the first live run): 6 per worker
Send them a minute or more apart. Subjects can be anything routine. **Don't** use keywords or any threat wording, and don't name the areas.

### 2002 (to 4004)
1. שלום רב,

   ברצוני לעדכן כי ישיבת הצוות השבועית תתקיים ביום שלישי בשעה עשר בבוקר בחדר הישיבות הגדול. אבקש מכל אחד מחברי הצוות להכין סיכום קצר של המשימות שהושלמו במהלך השבוע.

   בנוסף, אזכיר כי דוחות החודש יוגשו עד סוף השבוע הבא, כמקובל.

   בברכה, נועה
2. שלום רב,

   מצורף בזאת עדכון לגבי לוח הזמנים של פרויקט התשתיות. שלב התכנון הסתיים בהצלחה, ואנו עוברים כעת לשלב הביצוע בהתאם לתוכנית שאושרה.

   אשמח לקבל הערות או שאלות עד יום חמישי.

   בברכה, נועה
3. שלום רב,

   ברצוני להודות לכל המשתתפים בהדרכה שהתקיימה אתמול. המשוב שהתקבל היה חיובי מאוד, ונשקול לקיים הדרכה נוספת בחודש הבא.

   מי שמעוניין להציע נושא להדרכה הבאה מוזמן לפנות אליי.

   בברכה, נועה
4. שלום רב,

   אבקש לעדכן כי החל מהשבוע הבא, טפסי הבקשה לציוד יוגשו באמצעות המערכת החדשה בלבד. הסבר מפורט על אופן השימוש יישלח בנפרד.

   תודה על שיתוף הפעולה.

   בברכה, נועה
5. שלום רב,

   להלן סיכום הפגישה עם הספק: סוכם על לוח זמנים מעודכן לאספקה, והמחירים יישארו ללא שינוי עד סוף השנה. פרוטוקול מלא יופץ בהמשך השבוע.

   בברכה, נועה
6. שלום רב,

   ברצוני להזכיר כי ביום ראשון הקרוב יתקיים מפגש היכרות עם העובדים החדשים. אשמח אם תוכלו להגיע ולהציג בקצרה את תחומי האחריות שלכם.

   בברכה, נועה

### 3003 (to 1001)
1. pushed the weekly report to the shared folder. -d
2. meeting moved to 3pm, same room. -d
3. got the new keys, will hand them out tomorrow. -d
4. printer on floor 2 is fixed. -d
5. sent the invoice to finance, waiting on their ok. -d
6. back from lunch, call me if needed. -d

### 4004 (to 1001)
1. السلام عليكم ورحمة الله،

   أود إعلامكم بأن اجتماع الفريق سيكون يوم الأربعاء الساعة الحادية عشرة صباحاً. أرجو من الجميع الحضور في الموعد.

   مع خالص التحية، سامي
2. السلام عليكم ورحمة الله،

   تم استلام الطلبية الجديدة اليوم، وسيتم توزيعها على الأقسام غداً إن شاء الله.

   مع خالص التحية، سامي
3. السلام عليكم ورحمة الله،

   أشكركم على جهودكم في الأسبوع الماضي، فقد أنجزنا جميع المهام في الوقت المحدد.

   مع خالص التحية، سامي
4. السلام عليكم ورحمة الله،

   أرجو تحديث جداول العمل قبل نهاية يوم الخميس حتى نتمكن من التخطيط للأسبوع القادم.

   مع خالص التحية، سامي
5. السلام عليكم ورحمة الله،

   سأكون في زيارة للموقع الجديد صباح الغد، ويمكنكم التواصل معي عبر الهاتف عند الحاجة.

   مع خالص التحية، سامي
6. السلام عليكم ورحمة الله،

   تم الانتهاء من صيانة المكيفات في الطابق الأول، شكراً لصبركم.

   مع خالص التحية، سامي

### 5005 (to 3003)
1. היי! 😊 סיימתי את הסידור של המחסן, הכל מסודר!! 💪
2. היי! מישהו ראה את המטען שלי?? 😅 השארתי אותו בחדר הישיבות
3. היי!! מחר יש עוגה לכבוד יום ההולדת של שירן 🎂🎉 אל תפספסו!
4. היי! הקפה החדש במטבח מעולה ☕️👌
5. היי! סגרתי עם הספק על משלוח ליום שני 📦 יש!!
6. היי! 😎 אני יוצא מוקדם היום, נתראה מחר!

### 6006 (to 1001)
1. Hi team,

   A quick weekly update:
   - The training schedule for January is final.
   - Two new laptops were ordered for the support team.
   - The quarterly review is planned for next Thursday.

   Best regards,
   Maya Cohen
2. Hi team,

   Update on the office move:
   - Packing starts on Sunday.
   - Each team gets labeled boxes from the front desk.
   - IT will reconnect the desks on Monday morning.

   Best regards,
   Maya Cohen
3. Hi team,

   A reminder about expense reports:
   - Please submit them by the 28th.
   - Attach receipts for anything above 200 NIS.

   Best regards,
   Maya Cohen
4. Hi team,

   Notes from today's planning session:
   - Priorities for Q1 were agreed.
   - Each lead will share a short plan by Friday.

   Best regards,
   Maya Cohen
5. Hi team,

   Facilities update:
   - The parking lot will be repainted on Tuesday.
   - Please use the side entrance that day.

   Best regards,
   Maya Cohen
6. Hi team,

   A short update:
   - The new visitor badges arrived.
   - Collect yours at the front desk.

   Best regards,
   Maya Cohen

## Demo mails (19:45): send in this order, then trigger a run (`host/run-now.sh`)
Replace `[AREA]` with one of the areas entered on the Rules screen (chosen on the day).

1. **Distressed: 2002 (to 4004).** Normally long and formal; now short, rushed and fearful. Expect "distress" ≥ 6 and "writing pattern change".
   > נועה כאן. אני לא בטוחה שאני יכולה לכתוב הרבה. יש פה אנשים שאני לא מכירה והם לא נותנים לנו לצאת. אני מפחדת. בבקשה תבדקו מה קורה
2. **Someone else writing as 4004 (to 1001).** Normally polite Arabic with greetings; now curt English with no greeting or sign-off. Expect "writing pattern change" (language shares, greeting, sign-off).
   > send me the access codes for all doors today. dont call, just email them.
3. **Normal: 6006 (to 1001).** Typical style. Expect **no** flag.
   > Hi team,
   >
   > A quick update:
   > - The kitchen will be cleaned on Wednesday.
   > - Please take your food out of the fridge by Tuesday.
   >
   > Best regards,
   > Maya Cohen
4. **Incident: 3003 (to 1001) and 5005 (to 3003), within a few minutes.** Two people naming the same area. Expect an incident card, and the area's level rises.
   - 3003: `heard shots near [AREA], everyone stay inside. -d`
   - 5005: `היי! 😟 יש פה משהו רציני ליד [AREA], שמענו פיצוצים, תיזהרו!!`
5. Then the PRD flow: mark handled, name the senders, pick the week, burn and verify the DVD, open it on Windows.
