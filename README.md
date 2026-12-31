# ArtCraft للمكتب على الهاتف — ArtCraft office apps on your phone

استضافة شخصية غير رسمية لنسخ الويب الرسمية من تطبيقات المكتب والإنتاجية
في [ArtCraft Crafting Apps](https://getartcraft.com/apps)، لتعمل من متصفح
الهاتف عبر GitHub Pages. صفحة التشغيل الرئيسية لكل التطبيقات على الموقع
الشقيق:
<https://artbookbyaya-design.github.io/artcraft-mobile/>

Unofficial personal hosting of the official web builds of the office /
productivity [ArtCraft Crafting Apps](https://getartcraft.com/apps), served
via GitHub Pages so they can be used from a phone browser. The main
launcher for all apps is on the sibling site:
<https://artbookbyaya-design.github.io/artcraft-mobile/>

## ما هذا؟ / What is this?

- هذا المستودع يحتوي فقط على صفحة عربية (`index.html`) وسكربت بناء
  (`build_site.py`) و GitHub Actions workflow.
- عند كل نشر، ينزّل الـ workflow أحدث نسخة ويب رسمية
  (`<app>-web-<version>.zip`) من إصدارات
  [`storytold/<app>`](https://github.com/storytold) على GitHub، يتحقق من
  بصمة SHA-256 مقابل `SHA256SUMS.txt` عند توفرها، ثم يفكّها داخل
  `site/<app>/` وينشر الموقع على GitHub Pages.
- التطبيقات المستضافة هنا هي الستة المكتبية: PdfCraft، WordCraft،
  DeckCraft، CADCraft، GridCraft، Craft Anything، بحجم يقارب
  **0.45 GB** بعد فكّ الضغط. سبب التقسيم: مجموع نسخ الويب الست عشرة
  **1.23 GB** يتجاوز حدّ GitHub Pages البالغ 1 GB للموقع الواحد،
  فتطبيقات الفن العشرة وصفحة التشغيل الرئيسية على المستودع الشقيق
  `artcraft-mobile` بحجم يقارب **0.79 GB**.

- This repo contains only an Arabic index page (`index.html`), a build
  script (`build_site.py`), and a GitHub Actions workflow.
- On each deploy, the workflow downloads the latest official web build
  (`<app>-web-<version>.zip`) from the
  [`storytold/<app>`](https://github.com/storytold) GitHub releases, verifies
  its SHA-256 against `SHA256SUMS.txt` when published, unzips it into
  `site/<app>/`, and deploys the site to GitHub Pages.
- Hosted here are the six office apps: PdfCraft, WordCraft, DeckCraft,
  CADCraft, GridCraft, and Craft Anything, about **0.45 GB** unzipped.
  Why split: all sixteen web builds together are **1.23 GB**, over
  GitHub Pages' 1 GB per-site cap, so the ten art apps and the main
  launcher live in the sibling repo `artcraft-mobile` at about
  **0.79 GB**.

## النسبة والترخيص / Attribution & licenses

التطبيقات من فريق **ArtCraft**، والمصدر على
[github.com/storytold](https://github.com/storytold). هذه الاستضافة غير رسمية
وليست تابعة لفريق ArtCraft أو معتمدة منه. التطبيقات مفتوحة المصدر برخص
MIT و/أو Apache-2.0 بحسب كل تطبيق؛ راجع ملفات الترخيص داخل كل نسخة ويب
وفي مستودعها الأصلي.

The apps are by the **ArtCraft** team; source at
[github.com/storytold](https://github.com/storytold). This hosting is
unofficial and not affiliated with or endorsed by the ArtCraft team. The apps
are open source under MIT and/or Apache-2.0 depending on the app; see the
license files inside each web build and its upstream repository.

## التحديثات / How updates work

- يعمل الـ workflow عند الدفع إلى `main`، يدويًا من تبويب Actions،
  وأسبوعيًا تلقائيًا، فيجلب دائمًا أحدث إصدار رسمي لكل تطبيق.
- ملف `versions.json` في الموقع المنشور يسجّل نسخة كل تطبيق وحجمه
  ونتيجة التحقق من البصمة، وتقرأه صفحة التشغيل الرئيسية لعرض النسخ.
- لتشغيل البناء محليًا:
  `python3 build_site.py --out site --apps pdfcraft wordcraft deckcraft cadcraft gridcraft craft-anything`
  (يحتاج Python 3.10+، دون أي مكتبات خارجية).

- The workflow runs on pushes to `main`, manually from the Actions tab, and
  weekly on a schedule, always fetching each app's latest official release.
- The published `versions.json` records each app's version, size, and
  checksum verification result; the main launcher reads it to show versions.
- To build locally:
  `python3 build_site.py --out site --apps pdfcraft wordcraft deckcraft cadcraft gridcraft craft-anything`
  (Python 3.10+, standard library only).

## نصائح للهاتف / Phone tips

- استخدم Safari حديثًا، ويفضّل الوضع الأفقي (Landscape)؛ واجهات التطبيقات
  مصممة أصلًا لسطح المكتب.
- أول تشغيل لكل تطبيق ينزّل عدة ميغابايتات؛ استخدم Wi-Fi إن أمكن.
- **لا يوجد حفظ تلقائي** في نسخ الويب: احفظ عملك أو صدّره قبل إغلاق
  التبويب أو إعادة تحميله.
- التطبيقات في مرحلة ألفا مبكرة / قيد التطوير، فتوقّع بطئًا أو أخطاء.
- كل تطبيق مغلف بطبقة هاتف تُحقن وقت البناء: ملاءمة تلقائية لعرض الشاشة
  في الوضع العمودي (مع زر «ملاءمة/حجم فعلي»)، شريط تحكم صغير (الرئيسية /
  ملء الشاشة)، مؤشر تحميل بالعربية، ودعم الإضافة إلى الشاشة الرئيسية
  (PWA) مع تخزين مؤقت يجعل التحميلات التالية أسرع.

- Use a current Safari, preferably in landscape; the app UIs are designed
  for desktop first.
- First launch of each app downloads several MB; prefer Wi-Fi.
- **No autosave** in the web builds: save or export your work before closing
  or reloading the tab.
- The apps are early alpha / in development, so expect slowness or bugs.
- Each app page gets a build-time phone wrapper: automatic fit-to-width
  in portrait (with a fit/actual-size toggle), a small control bar
  (home / fullscreen), an Arabic loading overlay, and PWA home-screen
  support with a cache-first service worker for faster repeat loads.

## حدود معروفة / Known limits

- حدّ GitHub Pages لحجم الموقع المنشور هو **1 GB**؛ هذا الموقع يقارب
  **0.45 GB** (قياس 2026-12-31) بهامش واسع تحت الحدّ.
- لا توجد نسخ iOS أصلية؛ كل شيء يعمل داخل المتصفح (WebAssembly).

- GitHub Pages caps a published site at **1 GB**; this site is about
  **0.45 GB** (measured 2026-12-31), comfortably under the cap.
- There are no native iOS builds; everything runs in the browser
  (WebAssembly).
