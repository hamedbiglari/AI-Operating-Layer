# AIOL | تاریخچه و برنامه توسعه

**Development History & Roadmap** · آخرین بازبینی: 2026-12-18 · شاخه ChatGPT

[معرفی محصول](AIOL_FOUNDER_EXPLANATION_FA.md) · [تاریخچه GitHub](https://github.com/hamedbiglari/AI-Operating-Layer/commits/ChatGPT/)

## ۱. نمای مدیریتی

| شاخص | آخرین وضعیت مستند |
|---|---|
| نخستین مبنای تحویل بازیابی‌شده | 2026-10-13؛ ثبت Git در 2026-10-14 |
| مرحله جاری | Batch 22؛ نتیجه نهایی هنوز دریافت نشده |
| آخرین آزمون جامع گزارش‌شده | 2237 موفق، 0 شکست، 1 skip (Batch 20C) |
| پوشش خطوط / شاخه‌ها | 91.45% / 76.05% — مبنای تاریخی |
| دروازه توسعه بعدی | 100% موفقیت آزمون‌ها و 100% پوشش خطوط و شاخه‌ها |

## ۲. مسیر تکامل محصول

| تاریخ میلادی | مرحله | دستاورد یا رویداد | وضعیت شواهد |
|---|---|---|---|
| پیش از 2026-10-13 | طراحی اولیه | شکل‌گیری ایده و ساخت مبنای AIOL | تاریخ شروع دقیق نامعلوم |
| 2026-10-14 | تحویل مبنا | ثبت نسخه تحویلی 13 اکتبر | [d192804](https://github.com/hamedbiglari/AI-Operating-Layer/commit/d1928048e32ba4df1bcfbb0ad8e2d2570e4df2f0) |
| 2026-10-21 | v4/v5 | سند استاندارد، حافظه، وظایف پایدار، DAG، محدودیت مدل، انتقال دانش | [db6d893](https://github.com/hamedbiglari/AI-Operating-Layer/commit/db6d893eba3e25bc65c2b2e3f527207e35c64a6b)؛ گزارش 1561 موفق، 2 شکست، 3 skip |
| 2026-10-25 | فارسی‌سازی دانش | ترجمه صفحه دانش و کنترل CI | [b1028b3](https://github.com/hamedbiglari/AI-Operating-Layer/commit/b1028b3fb0d8ecf62e6c553c6506761ddfd6016d)؛ 106 بررسی مرورگر در پیام commit |
| 2026-11-01 تا 03 | حساب و منابع | امنیت ایمیل، مدیریت منابع، شواهد، حذف و بازیابی کاربر، WordPress | commitهای جدول بخش ۳ |
| 2026-11-18 تا 21 | امنیت و عملیات | حریم خصوصی چت، نگهداری و حسابرسی، CI و همکاری عامل‌ها | commitهای بخش ۳ |
| 2026-11-24 تا 29 | گراف و وب‌سایت | آزمون روابط، گراف ده‌مرحله‌ای، سایت و داشبورد | گزارش گفتگو و commit؛ دامنه کامل نیازمند ممیزی |
| 2026-12-01 تا 06 | داشبورد و مدیریت | دسترسی مدیر، بازیابی، مالی، حساب‌ها | گزارش گفتگو؛ تأیید کامل نامعلوم |
| 2026-12-07 تا 12 | تحقیق جامع | جست‌وجوی انبوه، انتخاب منابع، ورود کلیدواژه و به‌روزرسانی دانش | گزارش گفتگو؛ در انتظار اعتبارسنجی |
| 2026-12-12 تا 14 | CI | بایگانی شکست‌ها و پاکسازی اجراها | Git و گزارش گفتگو |
| 2026-12-17 | Batch 20C | آزمون جامع و استخراج شکاف پوشش | گزارش محلی؛ 2237 موفق، 1 skip |
| 2026-12-18 | R5 | اصلاح تراکنش ذخیره منابع و پیوست‌ها، بازیابی و مهاجرت 0107 | گزارش Codex: 323 موفق؛ پنج ماژول هدف 100% خط و شاخه؛ نه کل بک‌اند |
| 2026-12-18 | Batch 22 | تثبیت جامع پیش از توسعه مصوب | در حال اجرا طبق آخرین گزارش |
| 2026-12-18 | مصوبات جدید | مدل‌ها، کیف پول، تحلیل مصرف و OPT-01 | در انتظار اجرا پس از دروازه کیفیت |

## ۳. دفتر شواهد Git — ترتیب زمانی

103 commit یکتا از نتایج قابل بازیابی فعلی؛ تاریخ و ساعت UTC، عنوان اصلی commit و پیوند مستقیم. این فهرست کامل همه شاخه‌ها نیست؛ پیام commit به‌تنهایی اثبات موفقیت آزمون نیست. برای تاریخچه کامل باید خروجی git log --all و گزارش‌های آزمون محلی نیز تطبیق داده شوند.

| تاریخ UTC | ساعت UTC | عنوان دقیق تغییر | مرجع |
|---|---|---|---|
| 2026-10-14 | 03:34:14 | Baseline: AIOL delivery as of 2026-10-13 (pre v4.0 work) | [d192804](https://github.com/hamedbiglari/AI-Operating-Layer/commit/d1928048e32ba4df1bcfbb0ad8e2d2570e4df2f0) |
| 2026-10-21 | 18:29:48 | v4/v5 implementation: durable AI jobs, memory lifecycle, knowledge transfer, task DAG, model limits | [db6d893](https://github.com/hamedbiglari/AI-Operating-Layer/commit/db6d893eba3e25bc65c2b2e3f527207e35c64a6b) |
| 2026-10-25 | 17:46:32 | feat(i18n): Knowledge screen fully translated, locked in CI | [b1028b3](https://github.com/hamedbiglari/AI-Operating-Layer/commit/b1028b3fb0d8ecf62e6c553c6506761ddfd6016d) |
| 2026-11-01 | 21:00:44 | feat(visibility): aggregate stats for detail screen | [d3d8e37](https://github.com/hamedbiglari/AI-Operating-Layer/commit/d3d8e37a4186b47e5b05ea36b79f17abeaf10faa) |
| 2026-11-01 | 21:02:15 | docs: AIOL_MEMORY v30 @ d3d8e37 | [66616ac](https://github.com/hamedbiglari/AI-Operating-Layer/commit/66616ac7bcb44b88d6ad2774f9238228b361f54a) |
| 2026-11-01 | 21:23:57 | fix(auth): secure email verification flow for profile changes | [ee50657](https://github.com/hamedbiglari/AI-Operating-Layer/commit/ee506571c911d71d0efe8ae90340153895ea3f4d) |
| 2026-11-01 | 21:31:36 | test(telemetry): fix timezone-dependent date assertions | [19e5fc4](https://github.com/hamedbiglari/AI-Operating-Layer/commit/19e5fc4562263cbaa5ac5fabe89ab33c8996ec52) |
| 2026-11-01 | 21:32:54 | docs: AIOL_MEMORY v31 @ 19e5fc4 | [1476cfc](https://github.com/hamedbiglari/AI-Operating-Layer/commit/1476cfc0447fb796f7f8e4d3e582695dfcb39882) |
| 2026-11-02 | 06:19:58 | feat(access): create new rules from the UI | [9500bcd](https://github.com/hamedbiglari/AI-Operating-Layer/commit/9500bcdc13fe7789703f9ec96c0b30fbff692938) |
| 2026-11-02 | 06:28:05 | feat(visibility): country, actor, and page breakdowns | [f43c7a9](https://github.com/hamedbiglari/AI-Operating-Layer/commit/f43c7a9029c4ffa2107bf7fc6ef7a2bd2abbb02d) |
| 2026-11-02 | 06:37:17 | feat(settings): font picker with two Persian fonts | [fe7f65a](https://github.com/hamedbiglari/AI-Operating-Layer/commit/fe7f65acbdcd735f652204da417829a9a1bcde0f) |
| 2026-11-02 | 06:53:43 | feat(auth): optional website field on signup | [f3f8f5a](https://github.com/hamedbiglari/AI-Operating-Layer/commit/f3f8f5a46d70c6dd45044f6ba5ef2b088d25b911) |
| 2026-11-02 | 07:06:57 | feat(auth): store marketing opt-in on signup | [f26fe15](https://github.com/hamedbiglari/AI-Operating-Layer/commit/f26fe153766c6fe0d74c6a24c4b75d4eb191eff9) |
| 2026-11-02 | 07:07:20 | docs: AIOL_MEMORY v32 @ f26fe15 | [65c86fe](https://github.com/hamedbiglari/AI-Operating-Layer/commit/65c86fe85152f4816cf316edfa973bb4d98597cc) |
| 2026-11-02 | 07:37:00 | feat(products): offer count and best availability in list | [3b2a2c1](https://github.com/hamedbiglari/AI-Operating-Layer/commit/3b2a2c1e07dbca6bb99f60c2db5dd8cad949e255) |
| 2026-11-02 | 07:55:32 | feat(access): decision column for each agent | [25dfc02](https://github.com/hamedbiglari/AI-Operating-Layer/commit/25dfc02fd7341d9b27a8814644247496b4e9d325) |
| 2026-11-02 | 08:09:10 | feat(visibility): per-platform observation breakdown | [7829c9b](https://github.com/hamedbiglari/AI-Operating-Layer/commit/7829c9b8a4ef881d23e81eab4da3a833f9cdee7a) |
| 2026-11-02 | 08:10:09 | docs: AIOL_MEMORY v33 @ 7829c9b | [810e161](https://github.com/hamedbiglari/AI-Operating-Layer/commit/810e161b2fa7f109d40cab40fdb5c8c96385df9e) |
| 2026-11-02 | 08:17:23 | feat(debts): name the Users view toggle Display mode | [b48df8a](https://github.com/hamedbiglari/AI-Operating-Layer/commit/b48df8aabbb97b8ac96b874be71af04bed259e4c) |
| 2026-11-02 | 08:22:58 | feat(debts): models declare the composite keys their FKs need | [44796d1](https://github.com/hamedbiglari/AI-Operating-Layer/commit/44796d1e65198e7d2c5b75b39ca757ecfb2d3275) |
| 2026-11-02 | 08:36:34 | feat(debts): fresh-database migration check script | [997e43a](https://github.com/hamedbiglari/AI-Operating-Layer/commit/997e43a35eff679e0b7c96c03139bcc338b84218) |
| 2026-11-02 | 08:37:56 | feat(debts): run the stalled-ingestion sweep | [43d959e](https://github.com/hamedbiglari/AI-Operating-Layer/commit/43d959ebc012f2fd1930fc58c5d0cd7ccd3dcbce) |
| 2026-11-02 | 08:54:29 | feat(debts): Source detail tabs for evidence, claims and knowledge | [a664f8b](https://github.com/hamedbiglari/AI-Operating-Layer/commit/a664f8b1ee4ff234f392fac69d4f4df087744d23) |
| 2026-11-02 | 09:05:45 | feat(debts): export the Sources list as CSV | [6f25ae4](https://github.com/hamedbiglari/AI-Operating-Layer/commit/6f25ae45f4c5c8a174adc89667805d7ba2423b88) |
| 2026-11-02 | 09:20:59 | feat(debts): delete a source that nothing depends on | [a82ea59](https://github.com/hamedbiglari/AI-Operating-Layer/commit/a82ea599754df2366588e48fab324f7558dd3b7c) |
| 2026-11-02 | 09:21:51 | docs(debt): P12-budget-race was already closed by P12-16 | [b330404](https://github.com/hamedbiglari/AI-Operating-Layer/commit/b330404659561d4931c5a918cac88ecd38d81e13) |
| 2026-11-02 | 09:23:08 | docs(debt): three Phase 3 rows were already closed | [9343221](https://github.com/hamedbiglari/AI-Operating-Layer/commit/9343221fe0bb8866c38a19b883448d9247359857) |
| 2026-11-02 | 09:24:24 | docs: AIOL_MEMORY v34 @ a82ea59 | [166bfd9](https://github.com/hamedbiglari/AI-Operating-Layer/commit/166bfd95767c7de605ecbcc464bc7b3a0afa9f81) |
| 2026-11-02 | 10:46:00 | feat(sources): archive and unarchive sources (migration 0056) | [624aa78](https://github.com/hamedbiglari/AI-Operating-Layer/commit/624aa783bc4b48d5da205d66ceb868d291f7fb81) |
| 2026-11-02 | 11:07:58 | feat(knowledge): evidence kind column and per-kind card (migration 0057) | [d89f64b](https://github.com/hamedbiglari/AI-Operating-Layer/commit/d89f64bb78e924b6c0416fd5a37794ebb3cbff2c) |
| 2026-11-02 | 15:23:40 | docs: add AIOL architecture overview | [8d28ce9](https://github.com/hamedbiglari/AI-Operating-Layer/commit/8d28ce9a731a1589a06b5c8b03ab54fd9167a7a9) |
| 2026-11-02 | 15:33:46 | docs: correct the tenancy foreign-key claim in ARCHITECTURE.md | [49b02af](https://github.com/hamedbiglari/AI-Operating-Layer/commit/49b02afbfdb3c43c596456188bb2931f14f12301) |
| 2026-11-03 | 04:03:01 | docs(debt): correct A3 scope and add the knowledge-chain gap | [aef4be6](https://github.com/hamedbiglari/AI-Operating-Layer/commit/aef4be60097b9176c9b3f224a8074ed2232bc81a) |
| 2026-11-03 | 04:19:46 | docs: AIOL_MEMORY v35 @ d89f64b — mid-Phase-B-4 handoff | [dfa3004](https://github.com/hamedbiglari/AI-Operating-Layer/commit/dfa3004136495d03f85cf9f1d677b2badfb9969b) |
| 2026-11-03 | 04:30:23 | feat(admin): user soft delete, restore, and purge (migration 0058) | [cfa93a7](https://github.com/hamedbiglari/AI-Operating-Layer/commit/cfa93a7d267260d71c924dde686f5648e1839174) |
| 2026-11-03 | 04:30:48 | docs(debt): log the security audit's confirmed findings | [0f4012f](https://github.com/hamedbiglari/AI-Operating-Layer/commit/0f4012f09da0cf652810ab7a94519dc0f356f62a) |
| 2026-11-03 | 04:31:37 | docs: AIOL_MEMORY v36 @ cfa93a7 | [5d7b98a](https://github.com/hamedbiglari/AI-Operating-Layer/commit/5d7b98a0736b7b1644a6f4a27b39fa7131a404c6) |
| 2026-11-03 | 05:02:25 | docs(debt): refresh SEC row line references at cfa93a7 | [6c4ea90](https://github.com/hamedbiglari/AI-Operating-Layer/commit/6c4ea90db2df4c17147c1f641574c5bb88ccadc5) |
| 2026-11-03 | 05:44:25 | feat(auth): count wrong guesses per login code (migration 0059) | [d6c5a20](https://github.com/hamedbiglari/AI-Operating-Layer/commit/d6c5a206bb7d3ea4ebbf63f8dfb839dc2f26bbc9) |
| 2026-11-03 | 09:50:36 | fix(auth): bind each email code to the request that asked for it | [11cbde0](https://github.com/hamedbiglari/AI-Operating-Layer/commit/11cbde07049810ba3ac4955416271a1d2e745376) |
| 2026-11-03 | 09:59:56 | fix(harness): send the code's challenge; 8 digits; no lock (SEC-login-code-lockout) | [2160dc9](https://github.com/hamedbiglari/AI-Operating-Layer/commit/2160dc9c88bcc5e000a9b5e3b4a7d75e6bf9a3a9) |
| 2026-11-03 | 10:06:58 | fix(apps): send the code's challenge; 8 digits; prove code sign-in in CI | [4226539](https://github.com/hamedbiglari/AI-Operating-Layer/commit/4226539b8877ca6488b763c493b6d8d423520f6f) |
| 2026-11-03 | 11:07:20 | docs: record the Phase 3 and CAPTCHA/PoW Persian strings | [cc1d1c7](https://github.com/hamedbiglari/AI-Operating-Layer/commit/cc1d1c79735f6ef27e7e411a3d493b34b43e9c49) |
| 2026-11-03 | 11:16:02 | fix(wordpress): escape &lt; &gt; & in the JSON-LD product block | [8e99e67](https://github.com/hamedbiglari/AI-Operating-Layer/commit/8e99e67eec721d5c13682bac526ffc9674fa8ff0) |
| 2026-11-03 | 11:33:12 | ci: run the WordPress plugin tests | [78d2d11](https://github.com/hamedbiglari/AI-Operating-Layer/commit/78d2d1149706701df26ae9a7e1c64c7b0226ad1f) |
| 2026-11-03 | 11:58:44 | docs(memory): Rule 22, feature review questions (owner requirement) | [731ff73](https://github.com/hamedbiglari/AI-Operating-Layer/commit/731ff73353085f9801b08a8880bff28d5850ab32) |
| 2026-11-03 | 12:10:55 | fix(auth): archiving a site disconnects its WordPress installation | [d4e8970](https://github.com/hamedbiglari/AI-Operating-Layer/commit/d4e89702195bf1ce0306f0bf49fc6bb6ba5c2953) |
| 2026-11-03 | 12:11:23 | test(wordpress): & in a product name round-trips through the JSON-LD block | [0b90da1](https://github.com/hamedbiglari/AI-Operating-Layer/commit/0b90da132cc788288d4b89422c84caada088d038) |
| 2026-11-03 | 12:12:17 | docs: AIOL_MEMORY v37 @ 0b90da1 | [62f2b99](https://github.com/hamedbiglari/AI-Operating-Layer/commit/62f2b9961f9ad6171640e5db1d84db652faef072) |
| 2026-11-03 | 14:10:48 | fix(chat): stop copying the question into the goal | [2243583](https://github.com/hamedbiglari/AI-Operating-Layer/commit/22435830c4a601c422cb9ffd1c668b1cb06ac2bb) |
| 2026-11-18 | 15:35:32 | fix(chat): durable owner-read privacy for chat, research, and knowledge | [9f24880](https://github.com/hamedbiglari/AI-Operating-Layer/commit/9f248807825d4ca692bb7af017eb93e24c78eedc) |
| 2026-11-18 | 17:22:03 | test(f1): target a guarded dedicated migration database | [61e5987](https://github.com/hamedbiglari/AI-Operating-Layer/commit/61e5987bc72035e7baf75beb3114ce6826817157) |
| 2026-11-18 | 17:22:43 | ci(f1): run the migration backfill test against a dedicated f1gate_ database | [e98e1d1](https://github.com/hamedbiglari/AI-Operating-Layer/commit/e98e1d15bd14110ac9f1990a10d03587b867444a) |
| 2026-11-18 | 17:48:22 | Revert "ci(f1): run the migration backfill test against a dedicated f1gate_ database" | [5ec92f9](https://github.com/hamedbiglari/AI-Operating-Layer/commit/5ec92f9843cd09ae04d22e452f330a79b6e49512) |
| 2026-11-18 | 17:48:25 | Revert "test(f1): target a guarded dedicated migration database" | [955f33e](https://github.com/hamedbiglari/AI-Operating-Layer/commit/955f33e7dc8cab53731c138315e7895f34306081) |
| 2026-11-18 | 17:48:28 | Revert "fix(chat): durable owner-read privacy for chat, research, and knowledge" | [7948d48](https://github.com/hamedbiglari/AI-Operating-Layer/commit/7948d48c2f4c36eb90360d519cedd0594a94f788) |
| 2026-11-18 | 17:56:06 | Reapply "ci(f1): run the migration backfill test against a dedicated f1gate_ database" | [9f33c10](https://github.com/hamedbiglari/AI-Operating-Layer/commit/9f33c103f7cf6ee3552f67e1329491f785e2e1f9) |
| 2026-11-18 | 17:56:06 | Reapply "test(f1): target a guarded dedicated migration database" | [4a8bad0](https://github.com/hamedbiglari/AI-Operating-Layer/commit/4a8bad0c4a0486d750e221f72d31b61ff417b742) |
| 2026-11-18 | 17:56:06 | Reapply "fix(chat): durable owner-read privacy for chat, research, and knowledge" | [fe3eba8](https://github.com/hamedbiglari/AI-Operating-Layer/commit/fe3eba8c5a3d7bd0d61cf1982d07b9a65953d4dc) |
| 2026-11-18 | 17:58:52 | test(redis): make test_limiter_failure_is_logged deterministic | [61678b6](https://github.com/hamedbiglari/AI-Operating-Layer/commit/61678b69285fcdf111cc3efa47c1f25975143003) |
| 2026-11-18 | 18:30:13 | test(redis): mock logger.warning directly to fix CI flakiness | [e6651d9](https://github.com/hamedbiglari/AI-Operating-Layer/commit/e6651d91a9495fe0ff6d4a5d58fffa827b05a907) |
| 2026-11-18 | 18:34:48 | docs: add AGENTS.md with context, output hygiene, graphify, and routing rules | [5fa8e4c](https://github.com/hamedbiglari/AI-Operating-Layer/commit/5fa8e4cf592f5118c6a5aa5882c63407b24b072a) |
| 2026-11-19 | 17:45:39 | Complete phase F chat retention and audit archives | [be691cf](https://github.com/hamedbiglari/AI-Operating-Layer/commit/be691cff07a071d67038400eff4f062bca2b2cab) |
| 2026-11-20 | 06:25:14 | Fix backend CI failures and warnings | [3a76d69](https://github.com/hamedbiglari/AI-Operating-Layer/commit/3a76d69bb62d93ea8427beed7ba90dcdb0df8021) |
| 2026-11-20 | 06:47:00 | Fix upload cascade and login code test assertions | [85d489c](https://github.com/hamedbiglari/AI-Operating-Layer/commit/85d489c502d317b91b8a2fe4589af8235b896e03) |
| 2026-11-20 | 08:23:39 | fix(security): reject reserved job-key prefixes on public job creation | [6829261](https://github.com/hamedbiglari/AI-Operating-Layer/commit/6829261995918277e24aa29696f7dd67c8140ea5) |
| 2026-11-20 | 08:55:15 | test(security): align chat privacy coverage with reserved job keys | [4bf1b36](https://github.com/hamedbiglari/AI-Operating-Layer/commit/4bf1b36c0e4e0e29010917572d9100d44d46bd6f) |
| 2026-11-20 | 09:57:01 | ci: run checks on the ChatGPT development branch | [a90d7cc](https://github.com/hamedbiglari/AI-Operating-Layer/commit/a90d7ccee1cfad25da1ccc92fd9cbe109d43cfdc) |
| 2026-11-20 | 10:38:41 | Merge pull request #1 from hamedbiglari/ChatGPT | [a0be108](https://github.com/hamedbiglari/AI-Operating-Layer/commit/a0be1087d7eaf411ffcfebbbf1989fd61c8051a5) |
| 2026-11-21 | 16:40:54 | docs: add CLAUDE.md token and workflow policy | [180f66d](https://github.com/hamedbiglari/AI-Operating-Layer/commit/180f66d8a68f4ab51df24cad95053560102c58a4) |
| 2026-11-21 | 16:42:44 | docs: define token-efficient Claude to Codex handoff protocol | [a5848b3](https://github.com/hamedbiglari/AI-Operating-Layer/commit/a5848b306b5e5894e0d4cb5b7600ac95fa589fc9) |
| 2026-11-21 | 16:53:13 | Merge pull request #2 from hamedbiglari/Claude | [6ad03cc](https://github.com/hamedbiglari/AI-Operating-Layer/commit/6ad03cc1ef4b281e21a8fbf17932898798b27f95) |
| 2026-11-21 | 16:57:15 | docs: update AIOL memory integration anchor | [9312415](https://github.com/hamedbiglari/AI-Operating-Layer/commit/93124153922ed2ae7903246768504bdebcb5407d) |
| 2026-11-21 | 17:00:09 | docs: establish branch-aware Claude Codex handoff contract | [5e71ddc](https://github.com/hamedbiglari/AI-Operating-Layer/commit/5e71ddc50cf3583e068e397ecde1ba8e08a8f40a) |
| 2026-11-21 | 17:02:51 | docs: preserve historical CI evidence in multi-agent memory | [554038a](https://github.com/hamedbiglari/AI-Operating-Layer/commit/554038ac860be3269844961ed6525cf705aaf118) |
| 2026-11-21 | 17:34:38 | Merge pull request #3 from hamedbiglari/Claude | [b56a3e5](https://github.com/hamedbiglari/AI-Operating-Layer/commit/b56a3e5734dbc62bd7030e11f5e3f71286ca262a) |
| 2026-11-21 | 17:40:53 | docs: reconcile F-1 F-2 implementation status with Git history | [3a94a79](https://github.com/hamedbiglari/AI-Operating-Layer/commit/3a94a799b122ffc81b5523d4617bed574ee842d3) |
| 2026-11-21 | 17:41:05 | docs: mark historical F findings superseded by committed implementation | [1fbb1b5](https://github.com/hamedbiglari/AI-Operating-Layer/commit/1fbb1b5053a4f7e9edb539be7daef026548c8b09) |
| 2026-11-21 | 19:58:19 | ci: verify celery beat is running in compose smoke test | [00e7562](https://github.com/hamedbiglari/AI-Operating-Layer/commit/00e7562955fbd6cece488160b5ef980eb6ea70e7) |
| 2026-11-24 | 16:48:13 | Merge pull request #4 from hamedbiglari/Claude | [208c355](https://github.com/hamedbiglari/AI-Operating-Layer/commit/208c35566dfd33a1ea8e175e3d1c6595f280b1f1) |
| 2026-11-27 | 12:41:03 | feat: add AIOL website and expand dashboard coverage | [7e9052d](https://github.com/hamedbiglari/AI-Operating-Layer/commit/7e9052dc679905cda31bdd2b9a5c14639c39f6d6) |
| 2026-11-27 | 12:51:01 | fix(ci): parse translation templates correctly | [7b6a173](https://github.com/hamedbiglari/AI-Operating-Layer/commit/7b6a17342b59f2b1a8465ba982832388fcd59fa7) |
| 2026-11-27 | 13:20:36 | Merge pull request #5 from hamedbiglari/ChatGPT | [55c6f17](https://github.com/hamedbiglari/AI-Operating-Layer/commit/55c6f170ecc51ce335f02910054eae19b400ef78) |
| 2026-11-27 | 13:51:22 | fix(security): neutralize all newsletter CSV cells | [2026986](https://github.com/hamedbiglari/AI-Operating-Layer/commit/2026986463415c140e9df4a051760133990f564d) |
| 2026-11-27 | 13:51:23 | test(security): cover subscriber CSV source injection | [13eca00](https://github.com/hamedbiglari/AI-Operating-Layer/commit/13eca0023ad456529c36d795ebee77d6c3f3c23e) |
| 2026-11-27 | 14:09:22 | docs: close subscriber CSV injection debt | [08fbbbb](https://github.com/hamedbiglari/AI-Operating-Layer/commit/08fbbbb0bf8a70051bffbc691d454f85ec4353f6) |
| 2026-11-27 | 14:29:54 | Merge pull request #6 from hamedbiglari/ChatGPT | [b046bc0](https://github.com/hamedbiglari/AI-Operating-Layer/commit/b046bc01925519fe6f76b49f131e0796c16a6815) |
| 2026-11-27 | 14:32:58 | fix(security): neutralize memory CSV fields | [8a88fc1](https://github.com/hamedbiglari/AI-Operating-Layer/commit/8a88fc10da2fafabfd5c02b420afd2c8e55697ba) |
| 2026-11-27 | 14:33:14 | test(security): cover memory CSV formula injection | [cf61433](https://github.com/hamedbiglari/AI-Operating-Layer/commit/cf61433d2e90e76efec513f5b98dd42c14165af7) |
| 2026-11-27 | 14:33:30 | docs: close memory export CSV injection debt | [d75174f](https://github.com/hamedbiglari/AI-Operating-Layer/commit/d75174f9b6c3e2aad7fc846b152d5dbc7db71f8d) |
| 2026-11-27 | 14:35:16 | test(security): exercise tab and BOM escapes correctly | [60a0be8](https://github.com/hamedbiglari/AI-Operating-Layer/commit/60a0be81a097023679e9137e973d01ccb973fd87) |
| 2026-11-27 | 14:52:03 | Merge pull request #7 from hamedbiglari/ChatGPT | [efa6387](https://github.com/hamedbiglari/AI-Operating-Layer/commit/efa63873b8584eb16f09744e10588674b3b26cb1) |
| 2026-11-27 | 14:59:03 | fix(security): reject unlinked agent job key collisions | [b6fa238](https://github.com/hamedbiglari/AI-Operating-Layer/commit/b6fa238c7535a3b0e14f6a4636d2b6e678f14a07) |
| 2026-11-27 | 14:59:05 | fix(security): reject unlinked synthesis job key collisions | [9b96460](https://github.com/hamedbiglari/AI-Operating-Layer/commit/9b96460009ba235a692a9598af632c24b122b7a9) |
| 2026-11-27 | 15:00:05 | test(security): reject pre-created agent jobs | [1651485](https://github.com/hamedbiglari/AI-Operating-Layer/commit/16514853b6de18d51e6fc899a9212079eb058a4c) |
| 2026-11-27 | 15:00:09 | test(security): reject pre-created synthesis jobs | [760a409](https://github.com/hamedbiglari/AI-Operating-Layer/commit/760a409afcab5457e10b72301f4896d60418ecc4) |
| 2026-11-27 | 15:00:26 | test(security): assert persisted agent job link | [5ef3b9c](https://github.com/hamedbiglari/AI-Operating-Layer/commit/5ef3b9cb52c92b45e7b6fc127c5ca413b71183f0) |
| 2026-11-27 | 15:45:12 | fix(ci): pin lxml to preserve DOCX conversion | [e4bba7e](https://github.com/hamedbiglari/AI-Operating-Layer/commit/e4bba7e6c81d96e016bd69394c456678db9a1051) |
| 2026-11-27 | 16:20:42 | docs(security): close internal job key precreation debt | [9334ffe](https://github.com/hamedbiglari/AI-Operating-Layer/commit/9334ffe800e629796cc3efcf1de6c66584f6ebb6) |
| 2026-11-27 | 16:37:43 | Merge pull request #8 from hamedbiglari/sec-job-key-precreate-20261127 | [8fa5d9d](https://github.com/hamedbiglari/AI-Operating-Layer/commit/8fa5d9d7558abefd2a77dd695982eb5dc96a5c47) |
| 2026-12-12 | 05:40:06 | docs(ci): preserve failed workflow history | [b9ecdd5](https://github.com/hamedbiglari/AI-Operating-Layer/commit/b9ecdd560a3a0678cb7e4a8c7a1f2f9905d1b9b1) |
| 2026-12-12 | 05:52:17 | docs(ci): archive invalid client workflow run 248 | [44480a5](https://github.com/hamedbiglari/AI-Operating-Layer/commit/44480a5f39a2eb55904dd8984002a0b4e082f227) |
| 2026-12-12 | 05:58:06 | Merge pull request #21 from hamedbiglari/ops/ci-failure-history-2026-12-12 | [994e8c6](https://github.com/hamedbiglari/AI-Operating-Layer/commit/994e8c62ff75ca26622b8320004d3490039f6b49) |

## ۴. مشخصات توسعه و سوابق مصوب

# تکمیل چشم‌انداز مؤسس — ۱۸ دسامبر ۲۰۲۶

این بخش مکمل متن اصلی مؤسس و جزء مشخصات رسمی، قطعی و الزام‌آور محصول AIOL است. تمامی ویژگی‌های این بخش به تصویب مؤسس رسیده‌اند و از تاریخ ۱۸ دسامبر ۲۰۲۶ در دامنه مصوب ساخت ابزار قرار دارند. وضعیت کدنویسی، استقرار و آزمون هر ویژگی جداگانه ثبت می‌شود و عدم تکمیل فعلی به معنای اختیاری بودن یا حذف آن نیست.

## شناخت پویای هوش‌های مصنوعی و انتخاب بهینه

هر مدل در وظایف متفاوت توانایی، دقت، سرعت، هزینه و محدودیت متفاوتی دارد. مدل‌ها در طول زمان تغییر می‌کنند و مدل‌ها و ارائه‌دهندگان جدید پدید می‌آیند. کاربر نباید برای هر مسئله مجبور به تحقیق مستقل درباره صدها مدل باشد. برای نمونه، استفاده فعلی از ChatGPT به معنای مناسب‌ترین بودن آن برای هر مسئله نیست؛ مدل دیگری یا حتی مدل اقتصادی‌تر همان خانواده ممکن است نتیجه مطلوب‌تری ارائه کند.

AIOL باید بانک جهانی مدل‌ها را مستقل از فهرست مدل‌های خریداری‌شده یا متصل نگهداری کند. مدیر با یک کلیک تحقیق جامع روزآمد را آغاز می‌کند؛ قوی‌ترین مدل تحقیقاتی مجاز و دارای بودجه، با ابزارهای واقعی جست‌وجو، منابع رسمی، مقالات، بنچمارک‌ها و مؤسسات مستقل را بررسی می‌کند. منابع ارزیابی در بک‌اند قابل افزودن، حذف، اصلاح، جایگزینی و اولویت‌بندی هستند. تاریخ، نسخه مدل، روش ارزیابی، محدودیت، عدم قطعیت، استناد، قیمت رسمی و قیمت مسیر واقعی ثبت می‌شوند. نتایج متعارض پنهان نمی‌شوند و پیشنهاد به‌روزرسانی پس از تأیید مدیر، نسخه‌بندی و قابل بازیابی است. رتبه‌بندی باید وظیفه‌محور باشد، نه یک رتبه مطلق برای همه کاربردها.

کاربر در باکس راهنمای انتخاب مدل، مسئله و نتیجه مورد انتظار را به زبان طبیعی توضیح می‌دهد. ابزار فیلترهای مناسب، مقایسه مستند و گزینه‌های بهینه از نظر کیفیت، سرعت، هزینه، زبان، ظرفیت زمینه، امنیت، دسترسی و قابلیت اطمینان را پیشنهاد می‌دهد. کارت مدل‌ها، لوگوهای مجاز، نمودارها، فیلتر و مرتب‌سازی، وضعیت اتصال و امکان خرید یا استفاده از اتصال اشتراکی و شخصی در رابط فارسی و انگلیسی، راست‌چین و چپ‌چین، روشن و تاریک و واکنش‌گرا ارائه می‌شوند.

## مسیریابی تطبیقی و همکاری مدل‌ها

در حالت دستی کاربر مدل را تعیین می‌کند؛ در حالت خودکار ابزار از سطح اقتصادی مناسب با حساسیت مسئله آغاز می‌کند. در صورت نارضایتی کاربر یا شکست واقعی معیار پذیرش (مثلاً شکست آزمون کد)، سطح استدلال یا مدل یا ارائه‌دهنده به‌صورت پلکانی تغییر می‌کند. مسائل حساس می‌توانند از سطح بالاتر آغاز شوند. خطای زیرساخت، شبکه، مجوز و پایگاه داده نباید با ضعف مدل اشتباه شود. سقف بودجه، تعداد تلاش، زمان، مجوز انتقال داده و توقف ایمن الزامی‌اند. تاریخچه، دلیل انتخاب، هزینه و نقاط بازیابی ثبت می‌شوند؛ مدل بعدی از آخرین نقطه معتبر ادامه می‌دهد و کارهای موفق را بی‌دلیل تکرار نمی‌کند.

وظایف به مراحل تخصصی تقسیم می‌شوند و مدل‌ها و ابزارها به‌صورت موازی یا ترتیبی همکاری می‌کنند: تحلیل مسئله، استخراج کلیدواژه، جست‌وجوی واقعی منابع، غربالگری، استخراج ادعا و شاهد، تحلیل تعارض، ترکیب دانش، گراف، کنترل استناد و بازبینی. هدف کاهش زمان و هزینه و افزایش کیفیت قابل سنجش است. ارکستریشن به‌تنهایی هدف نیست؛ شناخت مدل، انتخاب تطبیقی، کنترل کیفیت، مالکیت دانش و مدیریت مالی در یک لایه عملیاتی مستقل از ارائه‌دهنده ترکیب می‌شوند.

## اتصال یکپارچه، استقلال و پرداخت

مدیر می‌تواند چند اتصال مستقیم، تجمیع‌کننده مانند GapGPT یا درگاه سازگار را با چند پروفایل تعریف کند. کشف مدل‌ها، سلامت اتصال و مجوزها بررسی می‌شوند. کاربر با یک حساب و یک شارژ، براساس تعرفه واقعی مدل‌های مجاز بین ارائه‌دهندگان جابه‌جا می‌شود، بدون نیاز به پرداخت جداگانه برای هر مدل. کاربر همچنین می‌تواند API Key و پروفایل‌های شخصی خود را تعریف و مسیریابی دستی یا خودکار را فقط میان اتصال‌های خودش انجام دهد. رمزنگاری کلیدها، جداسازی حساب‌ها، کنترل دسترسی، رضایت انتقال داده و ثبت حسابرسی ضروری‌اند؛ اتصال شخصی به‌تنهایی تضمین محرمانگی نیست.

پرداخت ریالی و اعتبار دلاری برای تسهیل دسترسی کاربران ایرانی، در چارچوب قوانین و شرایط ارائه‌دهندگان، پیش‌بینی می‌شود. مدیر نرخ تبدیل، مالیات قانونی و کارمزد را تعیین می‌کند. مالیات و کارمزد از مبلغ ناخالص شارژ کسر می‌شوند؛ مثلاً شارژ یک دلار با نرخ نمونه ۲۹۴۰۰۰ تومان، مالیات ۱۰٪ و کارمزد ۳٪، اعتبار خالص ۰٫۸۷ دلار ایجاد می‌کند. هزینه مصرف براساس توکن ورودی، خروجی، کش و سایر واحدهای واقعی، تعرفه ثبت‌شده هنگام درخواست، رزرو و تسویه دقیق و بدون کسر مضاعف محاسبه می‌شود. دفتر مالی تغییرناپذیر، تاریخچه، گزارش مدیر برای هر کاربر، برداشت و بازپرداخت مجاز، محدودیت و تطبیق مالی لازم‌اند. رابط کیف پول ساده و راهنمای تعرفه شفاف باشد. هدف کارمزد رقابتی و کاهش هزینه واسطه‌گری است؛ برتری قیمتی و بی‌نظیر بودن جهانی نیازمند شواهد مستقل است.

دانش تولیدشده دارایی ماندگار، مستند، نسخه‌دار و قابل بازیابی است؛ با انتخاب مالک و مجوزهای تعریف‌شده می‌تواند خصوصی، سازمانی، مشترک یا عمومی باشد و به وب‌سایت‌ها، انسان‌ها، ماشین‌ها، عامل‌ها و تجارت متصل شود.

## مشخصات مصوب ویژگی‌های ابزار و توسعه آینده (Approved Product & Future Development Specifications)

تمام موارد زیر ویژگی‌های مصوب و الزامی محصول هستند. FUT-01 تا FUT-05 و بخش‌های مرتبط با تحقیق و دانش در FUT-11 و FUT-12 در دامنه توسعه جاری قرار دارند و باید از امروز در برنامه اجرایی لحاظ شوند. FUT-06 تا FUT-10 مشخصات مصوب توسعه آتی موتورهای عمومی هستند. اولویت فعلی تحقیق جامع منابع و تولید دانش جامع مستند است؛ توسعه عمومی چندرسانه‌ای نباید این مأموریت را به تأخیر اندازد. وضعیت عملیاتی هر ویژگی فقط با شواهد آزمون تأیید می‌شود.

| شناسه | دامنه توسعه | معیار پذیرش |
| --- | --- | --- |
| FUT-01 | درگاه عمومی ارائه‌دهندگان، کشف مدل و پروفایل‌های مدیر و کاربر | اتصال مجاز چندگانه، آزمون قابلیت و سلامت، جداسازی و لغو دسترسی |
| FUT-02 | بانک جهانی مدل‌ها و تحقیق یک‌کلیکی با منابع ارزیابی قابل تنظیم | گزارش مستند، تاریخ‌دار، نسخه‌دار، تأیید مدیر و بازیابی |
| FUT-03 | راهنمای طبیعی انتخاب مدل و مقایسه وظیفه‌محور | فیلتر و پیشنهاد قابل توضیح با قیمت، کیفیت، سرعت و محدودیت |
| FUT-04 | مسیریابی تطبیقی، تقسیم وظایف و افزایش پلکانی قدرت | آزمون شکست و بازیابی، سقف هزینه و زمان، ثبت دلیل و عدم تکرار بی‌نتیجه |
| FUT-05 | کیف پول، تعرفه و API اختصاصی AIOL برای ابزارهایی مانند Codex و OpenCode | کلید قابل لغو، سهمیه، صورتحساب واقعی، تسویه بدون تکرار، رعایت مجوز ارائه‌دهنده |
| FUT-06 | اجرای عمومی وظایف و گفت‌وگو، برنامه‌نویسی و تحلیل داده | محیط اجرایی محدود، معیار پذیرش واقعی، تأیید اقدامات حساس و خروجی قابل بازیابی |
| FUT-07 | تولید و ویرایش تصویر و طراحی | انتخاب مدل تصویری، خروجی واقعی، حقوق محتوا و هزینه قابل اندازه‌گیری |
| FUT-08 | تولید و ویرایش ویدئو | اجرای غیرهمزمان، پیشرفت واقعی، خروجی قابل دریافت و کنترل هزینه |
| FUT-09 | تولید موسیقی، صوت، گفتار و تبدیل گفتار به متن | قابلیت واقعی مدل، رضایت و حقوق صدا، خروجی استاندارد و تعرفه واحد مصرف |
| FUT-10 | تولید اسناد، ارائه، صفحات گسترده و گزارش‌های تحلیلی | فایل واقعی قابل ویرایش، اعتبارسنجی ساختار و صحت محتوا |
| FUT-11 | Embedding، بازیابی چندوجهی و پردازش اسناد | ارزیابی کیفیت بازیابی، منشأ دقیق، پشتیبانی متن و تصویر و سایر قالب‌های مجاز |
| FUT-12 | همکاری، انتشار و اشتراک دانش و اتصال به تجارت و عامل‌ها | مجوز دقیق، نسخه‌بندی، استناد، API و ثبت حسابرسی |

معماری دسته‌بندی مدل‌ها از ابتدا توسعه‌پذیر باشد: گفت‌وگو، استدلال، تحقیق جامع و علمی، تولید دانش، برنامه‌نویسی، تصویر، ویدئو، موسیقی، صوت، ارائه، سند و Embedding. وجود دسته در کاتالوگ به معنای آماده بودن موتور اجرایی آن نیست.

### ترتیب توسعه و کنترل کیفیت

ابتدا تثبیت تراکنش‌ها و اجرای کامل آزمون‌های بک‌اند؛ سپس بازبینی قابلیت‌های موجود، درگاه ارائه‌دهندگان، انتخاب تطبیقی، موتور تحقیق جامع، بانک مدل‌ها، مالی و رابط کاربری. قابلیت‌های عمومی آینده پس از تثبیت مأموریت اصلی و تصویب دامنه هر مرحله اجرا شوند. برای هر مشخصه، وضعیت واقعی، وابستگی، معیار پذیرش، آزمون، هزینه و شواهد ثبت شود. هدف کیفیت پروژه موفقیت تمام آزمون‌ها و پوشش ۱۰۰٪ خطوط و شاخه‌ها بدون تضعیف آزمون یا استثنای مصنوعی است؛ پوشش به‌تنهایی تضمین آمادگی تولید نیست.


### الزام اجرایی مصوبه مؤسس

از تاریخ ۱۸ دسامبر ۲۰۲۶، شناخت و ارزیابی روزآمد مدل‌ها، مدیریت پویای نهادهای ارزیاب، تحقیق یک‌کلیکی، راهنمای طبیعی انتخاب مدل، مسیریابی دستی و خودکار، ارتقای پلکانی میان مدل‌ها و شرکت‌ها، تقسیم وظایف، حافظه و نقاط بازیابی مشترک مجاز، اتصال اشتراکی و اختصاصی چندگانه، کیف پول ریالی با اعتبار دلاری، تعرفه رقابتی و شفاف، مالکیت و انتشار دانش، همگی ویژگی‌های قطعی AIOL هستند. تیم توسعه موظف است قابلیت‌های موجود را بازبینی و موارد ناقص یا غایب را در برنامه توسعه جاری تکمیل کند؛ هیچ‌یک صرفاً به دلیل نبود پیاده‌سازی فعلی از مشخصات محصول حذف نشود. همه اهداف و الزامات قبلی مؤسس همچنان معتبرند. این مصوبه جایگزین شواهد پیاده‌سازی یا آزمون نیست و مجوز دور زدن کنترل امنیت، بودجه یا قوانین ارائه‌دهندگان محسوب نمی‌شود.




## ۵. سوابق و معیارهای پذیرش پیشین (حفظ کامل)

# تاریخچه و برنامه توسعه AIOL

سند مستقل و دائمی توسعه؛ ایجاد ۲۰۲۶-۱۲-۱۸ ساعت ۱۵:۰۵ ایران (UTC+03:30). معرفی محصول: [درباره AIOL](AIOL_FOUNDER_EXPLANATION_FA.md).

## قواعد نگهداری الزامی

هر پیشنهاد یا تغییر دامنه یک شناسه، عنوان دقیق، خلاصه، تاریخ و ساعت پیشنهاد، اولویت و معیار پذیرش داشته باشد. هنگام شروع، پایان کدنویسی، اجرای آزمون، تأیید موفقیت، انتشار و بازگشایی، تاریخ و ساعت واقعی هر رویداد، شاخه/commit، شواهد آزمون و وضعیت ثبت شود. تاریخ نامعلوم صریحاً نامعلوم بماند. سابقه قبلی حذف نشود؛ اصلاحات با رویداد جدید ثبت شوند. وضعیت‌ها: پیشنهاد، مصوب، در حال اجرا، پیاده‌سازی‌شده ولی آزمون‌نشده، آزمون‌شده، تأییدشده، منتشرشده، مسدود. هیچ قابلیت بدون شواهد موفقیت آزمون تأییدشده نامیده نشود. پس از تأیید، سند معرفی نیز همزمان به‌روزرسانی شود؛ اهداف و قابلیت‌های مصوب جدید از زمان پیشنهاد با برچسب برنامه‌ریزی‌شده در معرفی درج شوند. این قاعده برای تمام گفتگوها و عامل‌های توسعه معتبر است.

## بازسازی اولیه تاریخچه (ناقص، نیازمند تطبیق با Git و گزارش‌های آزمون)

| تاریخ | عنوان | خلاصه و وضعیت |
|---|---|---|
| آغاز پروژه — تاریخ دقیق نامعلوم | طراحی مرجع دانش جامع | گردآوری منابع، شواهد، گراف، نسخه‌بندی و شکاف‌ها؛ تاریخچه اولیه باید از Git و مستندات بازسازی شود |
| ۲۰۲۶-۱۱-۲۴ | آزمون جداسازی جست‌وجوی گراف | گزارش گفتگو: ۲۰ آزمون موفق پس از اصلاح؛ شواهد اصلی نیازمند تطبیق |
| ۲۰۲۶-۱۱-۲۹ | گراف ده‌مرحله‌ای | گزارش موفقیت دامنه فعلی؛ تکمیل کل گراف تأیید نشده |
| ۲۰۲۶-۱۲-۰۱ تا ۰۶ | داشبورد، دسترسی، بازیابی، مالی | درخواست و توسعه گزارش‌شده؛ وضعیت هر قابلیت نیازمند ممیزی |
| ۲۰۲۶-۱۲-۰۷ تا ۱۲ | جست‌وجوی انبوه و به‌روزرسانی دانش | انتخاب هزاران منبع، ورود کلیدواژه، شکاف و نسخه‌بندی؛ تأیید نهایی در انتظار |
| ۲۰۲۶-۱۲-۱۷ | Batch 20C | گزارش ۲۲۳۷ موفق، ۱ skip، صفر شکست؛ پوشش خط ۹۱٫۴۵٪ و شاخه ۷۶٫۰۵٪؛ مبنای تاریخی نه نتیجه فعلی |
| ۲۰۲۶-۱۲-۱۸ | R5 تراکنش و بازیابی | گزارش Codex و آثار acceptance؛ نیازمند ممیزی مستقل؛ ساعت دقیق تأیید نامعلوم |
| ۲۰۲۶-۱۲-۱۸ | Batch 22 تثبیت بک‌اند | طبق آخرین گزارش در حال اجرا؛ نتیجه نهایی نامعلوم |
| ۲۰۲۶-۱۲-۱۸ | مصوبات FUT-01 تا FUT-12 | دامنه محصول، انتخاب مدل بدون کد، مالی و گزارش مصرف؛ جزئیات در معرفی و ثبت زیر؛ ساعت پیشنهادهای قبلی نامعلوم |
| ۲۰۲۶-۱۲-۱۸ ۱۵:۰۵ | تفکیک اسناد محصول و توسعه | مصوبه مؤسس؛ ثبت مستقل تاریخچه و همگام‌سازی معرفی پس از تأیید |

## ارجاعات مستند تغییرات امروز

- معرفی و دامنه مصوب: commits 1d1c0d358843669d7cfc9880fda5ed47648cf6c0 و 77a8059e8176af7094ee877bd442beef0735383f.
- تغییر مدل بدون کدنویسی: 1a79d9c7f41f22e0efec762191a01bfcea6e9fb6.
- کیف پول و تحلیل مصرف: f88e10d623d77afd153fb55c856fcb48c89a4eac.
- بهینه‌سازی کش و دروازه کیفیت: 6b35ee011368fcd6b12a7e526d5acffa89d07f09.

## ثبت مصوبات و معیارهای پذیرش

## دفتر پیشنهادهای مصوب توسعه پس از تثبیت کیفیت — ۱۸ دسامبر ۲۰۲۶

زمان ثبت: ۲۰۲۶-۱۲-۱۸، ساعت ۱۴:۵۹:۴۷ به وقت ایران (UTC+03:30). این زمان، زمان ثبت درخواست فعلی مؤسس است؛ ساعت دقیق پیشنهادهای قبلی در دسترس نیست.

**دروازه شروع:** پس از تکمیل موفقیت ۱۰۰٪ آزمون‌ها و پوشش ۱۰۰٪ خطوط و شاخه‌های کد، بدون تضعیف آزمون، حذف مصنوعی پوشش یا پنهان‌کردن شکست‌ها. این مصوبه ترتیب اجرای بخش‌های توسعه پس از تثبیت را روشن می‌کند و اهداف قبلی را حذف نمی‌کند. وضعیت همه موارد زیر: مصوب، در انتظار اجرا و اعتبارسنجی.

| شناسه | عنوان | اولویت | خلاصه |
|---|---|---|---|
| OPT-01 | موتور بهینه‌سازی مصرف توکن و مدیریت کش | P0 — بسیار بالا | کاهش هزینه و تأخیر پردازش هزاران منبع با حفظ کیفیت، امنیت و قابلیت ردیابی |
| FUT-01 تا FUT-04 | درگاه چندارائه‌دهنده، بانک مدل‌ها و مسیریابی | P0 | کشف مدل، تحقیق یک‌کلیکی و نهادهای ارزیاب قابل تنظیم، انتخاب طبیعی و دستی بدون کدنویسی، انتخاب خودکار و ارتقای پلکانی، تقسیم وظایف و ادامه از checkpoint |
| FUT-05 | کیف پول و مرکز تحلیل مصرف | P0 | شارژ ریالی با اعتبار USD، کسر مالیات و کارمزد طبق فرمول مصوب، گزارش دقیق درخواست و توکن و هزینه |
| FUT-11 / FUT-12 | تحقیق جامع، بازیابی و دانش مستند | P0 | تکمیل مأموریت اصلی، پوشش منابع، نسخه‌بندی، شکاف‌ها، شواهد و کنترل دسترسی |

### OPT-01 — Token & Cache Optimization Engine

تاریخ و ساعت ثبت پیشنهاد: ۲۰۲۶-۱۲-۱۸ ۱۴:۵۹:۴۷ +03:30. اولویت بسیار بالا (P0). خلاصه: طراحی موتور مستقل بهینه‌سازی مصرف توکن و کش در هسته AIOL برای کاهش هزینه و زمان تحقیق جامع، بدون کاهش پوشش منابع یا کیفیت شواهد.

- پیش از پیاده‌سازی، قابلیت و تعرفه واقعی کش هر مدل/مسیر API، شرایط تطابق پیشوند، TTL، حداقل طول، خواندن/نوشتن کش و سیاست نگهداری داده از مستندات رسمی و آزمون واقعی بررسی و نسخه‌بندی شود. قابلیت نامعلوم یا پشتیبانی‌نشده صریحاً ثبت شود.
- دستورالعمل‌ها، تعریف ابزارها و ساختار ثابت درخواست با ترتیب پایدار در ابتدا و داده متغیر در انتها قرار گیرند، در صورت سازگاری با قرارداد ارائه‌دهنده. زمان‌بندی و دسته‌بندی درخواست‌ها برای استفاده مجدد از کش بهینه شود، بدون ارسال توکن اضافی صرفاً برای افزایش نرخ کش.
- کش محاسباتی ارائه‌دهنده، حافظه پایدار عملیات و کش نتایج تحلیل منابع سه سازوکار مستقل باشند. نتایج معتبر با کلید شامل نسخه منبع، محتوا، مدل/تنظیمات و نسخه خط لوله و مجوز بازاستفاده شوند؛ تغییر منبع، سیاست یا کیفیت باعث اعتبارسنجی مجدد یا ابطال هدفمند شود. هیچ منبع لازم صرفاً برای کاهش هزینه حذف نشود.
- جداسازی tenant و مجوز انتقال داده، رمزنگاری، سیاست نگهداری و حذف، عدم افشای کلید یا متن خصوصی در گزارش‌ها، و عدم بازاستفاده کش خصوصی میان کاربران الزامی است. کش خارجی فقط در حدود سیاست و تضمین‌های واقعی ارائه‌دهنده فعال شود.
- ثبت توکن ورودی کل، ورودی بدون کش، خواندن/نوشتن کش، خروجی و استدلال در صورت گزارش؛ نرمال‌سازی بدون دوباره‌شماری، تعرفه زمان درخواست، هزینه واقعی و صرفه‌جویی تخمینی نسبت به مبنای روشن، نرخ cache hit، تأخیر و هزینه ایجاد کش. مقدار نامعلوم از صفر متمایز باشد. انتخاب مدل با هزینه مؤثر، کیفیت، ظرفیت و بودجه انجام شود؛ انتقال کش میان مدل‌ها یا شرکت‌ها فرض نشود.
- کنترل دستی/خودکار سیاست بهینه‌سازی در محدوده مجاز، توقف امن در سقف بودجه، ثبت دلیل تصمیم و امکان بازگشت تنظیمات. در نبود کش، اجرای عادی و صحیح ادامه یابد.
- معیار پذیرش: آزمون مقایسه‌ای واقعی با ورودی ثابت و متغیر، کش سرد/گرم و منقضی، تغییر مدل، ابطال منبع، جداسازی کاربران، صحت دفتر مالی، عدم دوباره‌شماری، کیفیت و پوشش شواهد معادل، بازیابی پس از قطع عملیات و آزمون بار. صرفه‌جویی با داده واقعی سنجیده شود؛ درصد تضمینی از پیش اعلام نشود. آزمون‌های جدید و پوشش خطوط و شاخه‌ها مطابق دروازه کیفیت پروژه باشند.

### تکمیل FUT-05 — فیلتر زمانی و نمودارهای مرکز تحلیل مصرف

ثبت تکمیلی در همین تاریخ و ساعت: پیش‌فرض تاریخ و ساعت شروع برابر نخستین مصرف ثبت‌شده و پایان برابر لحظه مشاهده گزارش؛ انتخاب دقیق تاریخ و ساعت، منطقه زمانی، بازه‌های سریع و دانه‌بندی خودکار یا دقیقه/ساعت/روز/هفته/ماه/فصل/سال. نمودار ستونی پیش‌فرض، خطی، حلقه‌ای و ستونی انباشته متناسب با معیار؛ تعداد درخواست‌ها مستقل از توکن‌ها، هزینه، تفکیک کش و خروجی. فیلترها بر تمام کارت‌ها، نمودارها، جدول و خروجی یکسان اعمال شوند. جست‌وجو، مرتب‌سازی، صفحه‌بندی سمت سرور، انتخاب ستون، فیلتر ذخیره‌شده، مقایسه بازه، بزرگ‌نمایی و جزئیات نمودار، خروجی حجیم غیرهمزمان، RTL/LTR و روشن/تاریک الزامی‌اند. این تکمیل نیز پس از دروازه کیفیت اجرا شود.

قابلیت‌های عمومی تصویر، ویدئو، صوت و برنامه‌نویسی و اتصال ابزارهای خارجی همچنان دامنه مستقل آینده هستند؛ موتور تولید دانش به Codex وابسته نیست. اجرای این مصوبه باید با بازبینی کد موجود و جلوگیری از ساخت موازی قابلیت‌های موجود آغاز شود.


### خلاصه منتقل‌شده از سند معرفی — OPT-01


وضعیت: مصوب، در انتظار اجرا و آزمون. AIOL باید با بهینه‌سازی درخواست‌ها، بهره‌گیری از کش واقعی ارائه‌دهندگان، حفظ حافظه مستقل و بازاستفاده امن از تحلیل معتبر منابع، هزینه و زمان تولید دانش را کاهش دهد، بدون کاهش پوشش و کیفیت. گزارش تفکیکی کش، ورودی، خروجی، هزینه و صرفه‌جویی، کنترل دستی و خودکار، ابطال هدفمند، امنیت و جداسازی کاربران جزء ویژگی‌های محصول هستند. میزان صرفه‌جویی پس از آزمون واقعی اعلام می‌شود.


طبق درخواست مؤسس در ۲۰۲۶-۱۲-۱۸، این قابلیت تا اجرای موفق آزمون‌ها فقط در سند توسعه نگهداری شود و پس از تأیید به معرفی محصول بازگردد.

## انتقال مشخصات در انتظار اجرا از سند معرفی — ۲۰۲۶-۱۲-۱۸

### تغییر آسان مدل و شرکت ارائه‌دهنده بدون نیاز به دانش برنامه‌نویسی (FUT-01 / FUT-04)

در روش‌های متداول اتصال مستقیم به API هوش مصنوعی، تغییر مدل یا شرکت ارائه‌دهنده ممکن است مستلزم اسکریپت‌نویسی، تغییر کد، پارامترهای درخواست یا فایل تنظیمات باشد. یکی از ویژگی‌های قطعی و اهداف اصلی AIOL حذف این پیچیدگی برای کاربر است: حتی کاربر مبتدی، بدون دانش برنامه‌نویسی، می‌تواند هر زمان که بخواهد در حالت دستی از منوی «اتصال و مدیریت هوش مصنوعی» شرکت ارائه‌دهنده و مدل مجاز موردنظر را انتخاب و تأیید کند. برای مثال، پس از اتصال GapGPT، تغییر DeepSeek Flash به DeepSeek Pro تنها با انتخاب مدل و تأیید انجام می‌شود. هسته AIOL تمام تغییرات لازم در مسیر اتصال، شناسه مدل و پارامترهای API را خودکار انجام می‌دهد؛ کاربر نیازی به اسکریپت، خط فرمان، ویرایش تنظیمات یا راه‌اندازی مجدد ندارد.

تغییر در عملیات جاری در نخستین نقطه امن انجام می‌شود و حافظه، منابع، شواهد، تاریخچه و پیشرفت معتبر حفظ می‌شوند. انتخاب دستی تا زمان تغییر صریح کاربر در محدوده انتخاب‌شده معتبر است و بازگشت ناخواسته به مدل پیش‌فرض ممنوع است. تغییر خودکار مدل نیز از همین هسته، طبق سیاست مجاز و بودجه، انجام می‌شود. مدل درخواستی، مسیر انتخاب‌شده و مدل گزارش‌شده توسط ارائه‌دهنده ثبت می‌شوند. موتور تحقیق جامع و تولید دانش مستقیماً با API ارائه‌دهندگان کار می‌کند و هیچ وابستگی اجرایی به Codex یا OpenCode ندارد؛ اتصال ابزارهای خارجی به API اختصاصی AIOL قابلیتی مستقل برای توسعه آینده است.

**معیار پذیرش:** کاربر مبتدی بتواند پس از اتصال اولیه، تنها از رابط گرافیکی بین مدل‌های مجاز یک ارائه‌دهنده یا ارائه‌دهندگان متصل جابه‌جا شود؛ درخواست بعدی در نقطه امن با تنظیمات جدید ارسال شود، انتخاب در محدوده تعیین‌شده پایدار بماند، پیشرفت معتبر حفظ شود و کنترل دسترسی، رضایت انتقال داده و بودجه رعایت شوند. این قابلیت در دامنه الزامی توسعه جاری است و تا آزمون واقعی، پیاده‌سازی‌شده تلقی نمی‌شود.




### تکمیل کیف پول و مرکز تحلیل مصرف (FUT-05)

تصاویر مرجع GapGPT ارسالی مؤسس در ۱۸ دسامبر ۲۰۲۶ مبنای تجربه کاربری ساده کیف پول، پیش‌فاکتور، کد تخفیف، نمودار هزینه و توزیع درخواست‌ها هستند؛ فرمول مالی مصوب AIOL همچنان کسر مالیات و کارمزد از شارژ ناخالص است، نه افزودن آنها به مبلغ پرداختی. مثال با نرخ نمونه ۲۹۴۱۹۱ تومان، شارژ ناخالص ۵ دلار، مالیات ۱۰٪ و کارمزد ۳٪: پرداخت ۱۴۷۰۹۵۵ تومان و اعتبار خالص ۴٫۳۵ دلار. نرخ، مالیات و کارمزد فقط توسط مدیر و مطابق مقررات تنظیم شوند. پیش‌فاکتور قبل از پرداخت، نرخ و تعرفه تثبیت‌شده، تخفیف معتبر، گردکردن سازگار با دفتر مالی و مبلغ خالص را شفاف نمایش دهد. واحد اعتبار USD است نه USDT.

داشبورد مصرف کاربر و مدیر باید کارت هزینه کل و تعداد درخواست، نمودار زمانی هزینه و تعداد درخواست، نمودار سهم مدل‌ها و بخش مستقل تعداد و هزینه توکن‌های ورودی کل، ورودی بدون کش، کش خوانده‌شده، کش نوشته‌شده در صورت گزارش، خروجی و استدلال در صورت گزارش داشته باشد. معنای شمارنده‌ها مطابق قرارداد هر ارائه‌دهنده نرمال شود؛ زیرمجموعه‌های ورودی یا خروجی دوباره جمع یا صورتحساب نشوند. داده ناموجود از صفر متمایز باشد. نرخ استفاده از کش، هزینه هر مدل و ارائه‌دهنده و تفکیک پروژه، دانش و مرحله عملیات قابل مشاهده باشد.

فیلتر تاریخ و ساعت شروع و پایان، منطقه زمانی، دانه‌بندی ساعت/روز/هفته/ماه/سال، ارائه‌دهنده، مدل، نوع توکن، هزینه، عملیات، دانش، وضعیت، انتخاب دستی/خودکار و اتصال شخصی/اشتراکی، جست‌وجوی شناسه درخواست و پروژه و مرتب‌سازی زمان/هزینه/توکن/مدت پاسخ الزامی‌اند. نمودارهای تعاملی با جزئیات، بزرگ‌نمایی و انتخاب بازه، جدول قابل گسترش جزئیات هر درخواست و خروجی Excel/CSV/PDF مطابق فیلترها ارائه شوند. جزئیات شامل زمان، شناسه، مدل درخواستی و گزارش‌شده، اتصال، وضعیت، توکن‌ها، تعرفه زمان درخواست، هزینه و مدت پاسخ باشد؛ کلید API و محتوای خصوصی در گزارش عمومی ثبت نشوند.

رابط فارسی/انگلیسی، RTL/LTR، روشن/تاریک، واکنش‌گرا و زیبا باشد. برای حجم زیاد داده از صفحه‌بندی سمت سرور، ایندکس مناسب، تجمیع آماری، بارگذاری تدریجی و خروجی غیرهمزمان حجیم استفاده شود. مدیر از مدیریت کاربران به گزارش هر کاربر و گزارش کلی دسترسی مجاز و حسابرسی‌شده داشته باشد. کاربر عادی فقط داده مجاز خودش را ببیند. معیار پذیرش: تطابق مجموع نمودار، جدول، خروجی و دفتر مالی برای فیلتر یکسان، عدم دوباره‌شماری کش، تفکیک هزینه واقعی از تخمین، آزمون بار و جداسازی حساب‌ها، و صحت پرداخت و تخفیف و تسویه بدون تکرار. این مشخصات الزامی توسعه جاری هستند و هنوز به معنای تأیید پیاده‌سازی نیستند.




این بخش‌ها و OPT-01 تا تأیید پیاده‌سازی و موفقیت آزمون‌ها در سند توسعه نگهداری شوند؛ پس از تأیید، معرفی محصول به‌روز شود.

## تجربه تحلیل مصرف

وضعیت: مصوب، در انتظار تأیید. بازه پیش‌فرض از نخستین مصرف تا لحظه مشاهده، انتخاب تاریخ و ساعت دقیق، دانه‌بندی خودکار یا دقیقه تا سال، نمودار ستونی، خطی، حلقه‌ای و انباشته، تعداد درخواست مستقل از توکن، فیلتر مشترک همه گزارش‌ها، جست‌وجو، صفحه‌بندی، مقایسه بازه و خروجی استاندارد.


طبق درخواست مؤسس در ۲۰۲۶-۱۲-۱۸، این بخش تا پیاده‌سازی و موفقیت آزمون‌ها در سند توسعه نگهداری شود.


## ۶. قاعده ثبت رویدادهای جدید

| شناسه | عنوان دقیق | تاریخ و ساعت پیشنهاد | شروع | پایان کد | آزمون و پوشش | تأیید | انتشار/commit | وضعیت |
|---|---|---|---|---|---|---|---|---|
| OPT-01 | بهینه‌سازی توکن و کش | 2026-12-18 14:59:47 +03:30 | — | — | — | — | — | مصوب P0 |

برای هر رویداد جدید یک سطر یا رکورد مستقل با تاریخ ISO 8601، منطقه زمانی، شرح کوتاه، شواهد و وضعیت اضافه شود. ویژگی‌های اجرایی در انتظار فقط در این سند بمانند؛ پس از موفقیت آزمون، معرفی محصول به‌روز شود. اهداف کلی مؤسس در معرفی محفوظ‌اند. تاریخ نامعلوم با «نامعلوم» ثبت شود. هیچ سابقه‌ای حذف نشود.


## مصوبه توسعه — نصب‌کننده‌ها و تکامل رقابتی (2026-12-18)

**وضعیت:** مصوب، در انتظار عبور از دروازه کیفیت؛ شروع پیاده‌سازی و آزمون هنوز ثبت نشده است.

### متن درخواست مؤسس

حتما همراه با دو خواسته قبلی این کار نیز بعد از پوشش کد ها انجام شود قابلیت نصب نرم افزار ها (exe و...) برای آنها ایجاد شود. ضمنا میخواهم تمام قابلیت هایی که در [Open WebUI](https://docs.openwebui.com/) و در مخزن [ragflow](https://github.com/infiniflow/ragflow) اورده شده است به پروژه من نیز افزوده شود. همچنین تمام قابلیت های محصولات و فناوری‌هایی که باید در ممیزی رقابتی بررسی شوند و در ابزار من برای بروزرسانی و بهبود و ارتقا و افزایش قدرت استفاده شوند (همه با تحقیق و مهندسی معکوس و.. پیاده شوند)

### معیار اجرایی پیشنهادی

- PKG-01: ساخت و آزمون نصب‌کننده‌های واقعی برای تمامی نرم‌افزارهای پروژه، از جمله EXE/MSI ویندوز و بسته‌های متناسب با پلتفرم‌های دیگر؛ نصب، ارتقا، حذف، حفظ داده، امضا و انتشار.
- COMP-01: ممیزی جامع نسخه‌دار Open WebUI و RAGFlow، مستندات، کد مجاز، معماری، API، رابط کاربری و آزمون عملی؛ ثبت تک‌تک قابلیت‌ها در ماتریس تطبیقی AIOL و تکمیل موارد ناقص یا غایب.
- COMP-02: تکمیل ممیزی رقابتی تمام محصولات و فناوری‌های شناسایی‌شده در تحقیق جامع قبلی و موارد جدید؛ ثبت منبع، نسخه، تاریخ، مجوز، شواهد، شکاف، طرح معماری، اولویت، معیار پذیرش و آزمون برای هر قابلیت. هیچ موردی بدون تصمیم مستند حذف نشود.
- مهندسی معکوس مجاز و پیاده‌سازی مستقل یا استفاده از کد مطابق مجوز و حقوق مالکیت فکری؛ عدم دور زدن کنترل دسترسی یا کپی غیرمجاز.
- حفظ همه مصوبات قبلی؛ شروع توسعه پس از موفقیت ۱۰۰٪ آزمون‌ها و پوشش ۱۰۰٪ خطوط و شاخه‌ها، بدون تضعیف آزمون‌ها. حفظ این دروازه برای تغییرات جدید و ثبت شواهد واقعی در لاگ‌بوک. قابلیت‌های تأییدنشده به عنوان تکمیل‌شده معرفی نشوند.
