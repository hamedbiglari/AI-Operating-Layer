# آرشیو تاریخچهٔ GitHub Actions — ۱۱ دسامبر ۲۰۲۶

این شاخه برای نگهداری snapshot اجراهای ناموفق GitHub Actions پیش از پاک‌سازی در نظر گرفته شده است.

## فایل‌ها

- `failed-workflow-runs-2026-12-11.json`: آرشیو کامل ۹۵۹ اجرای ناموفق، شامل شناسه، workflow، branch، commit، شمارهٔ اجرا، زمان‌ها و پیوند هر اجرا.
- `delete-failed-workflow-runs.ps1`: اسکریپت PowerShell 5.1 برای حذف همان شناسه‌های آرشیوشده با GitHub REST API. حذف فقط با گزینهٔ صریح `-Delete` انجام می‌شود.

## کامل‌بودن snapshot

Snapshot از endpoint اجراهای GitHub Actions با فیلتر `status=failure` گرفته شد و هر ۱۰ صفحهٔ پاسخ را شامل می‌شود: ۹ صفحهٔ ۱۰۰تایی و صفحهٔ آخر با ۵۹ مورد. تعداد شناسه‌های یکتا و تعداد گزارش‌شده هر دو ۹۵۹ است.

توزیع:

| Workflow | تعداد |
|---|---:|
| Backend CI | ۳۹۲ |
| WordPress plugin CI | ۳۶۶ |
| Client suite CI | ۲۰۱ |

## یافته‌های بررسی

- در شاخهٔ PR #18، تعداد ۳۵ اجرای ناموفق ثبت شده است: ۱۸ مورد Backend CI و ۱۷ مورد WordPress plugin CI.
- دو اجرای آخر PR #18، یعنی Backend run #601 و WordPress plugin run #450، حدود ۳ تا ۴ ثانیه پس از ایجاد fail شدند. jobهای بررسی‌شده `steps=null` و `logs_url=null` داشتند و دانلود لاگ با `BlobNotFound` شکست خورد. این با fail پیش از اجرای runner سازگار است.
- در snapshot کل مخزن، ۸۷۸ اجرا در کمتر از ۱۰ ثانیه خاتمه یافته‌اند و ۸۱ مورد ۱۰ ثانیه یا بیشتر طول کشیده‌اند. زمان کوتاه به‌تنهایی اثبات علت نیست.
- دست‌کم دو اجرای قدیمی‌تر واقعاً به مرحلهٔ `Run tests` رسیده و همان مرحله fail شده است. بنابراین نباید همهٔ شکست‌های تاریخی را یک مشکل runner دانست.
- شواهد فعلی برای شکست‌های تازهٔ PR بیشتر به تخصیص/دسترس‌پذیری runner یا محدودیت/policy حساب Actions اشاره می‌کند؛ علت سمت GitHub بدون دسترسی لاگ‌ها و تنظیمات حساب قطعی نشده است.
- GitHub Actions روی شاخهٔ ChatGPT تا ۱ دسامبر ۲۰۲۶ اجرای موفق داشته است. این به‌تنهایی علت مشکل فعلی را مشخص نمی‌کند.

## محدودیت آرشیو

این snapshot فراداده و پیوند اجراها را نگه می‌دارد، نه محتوای خام logها. پس از حذف runها از Actions، خود GitHub logها و صفحهٔ اجرا را پاک می‌کند؛ این فایل برای نگهداری شناسه‌ها و اطلاعات تشخیصی باقی می‌ماند.

## پاک‌سازی

اتصال GitHub مورد استفاده برای این بررسی امکان فهرست‌کردن و rerun را دارد، اما endpoint حذف workflow-run را در اختیار نمی‌گذارد. اسکریپت کنار آرشیو آماده شده است. برای اجرای آن، توکن محلی باید مجوز `Actions: write` داشته باشد و ابتدا dry-run انجام شود.

## اجرای پاک‌سازی از PowerShell

ابتدا آرشیو و اسکریپت را در پوشهٔ موقت دریافت کنید. اجرای اول فقط dry-run است و چیزی حذف نمی‌کند؛ اجرای دوم حذف را آغاز می‌کند و به توکن دارای مجوز `Actions: write` نیاز دارد.

```powershell
$archiveBranch = 'ops/ci-failure-archive-2026-12-11'
git fetch origin $archiveBranch
if ($LASTEXITCODE -ne 0) { throw 'دریافت شاخهٔ آرشیو ناموفق بود.' }

$archivePath = Join-Path $env:TEMP 'aiol-failed-workflow-runs-2026-12-11.json'
$scriptPath = Join-Path $env:TEMP 'aiol-delete-failed-workflow-runs.ps1'

git show "origin/$archiveBranch:docs/ci-history/failed-workflow-runs-2026-12-11.json" |
    Set-Content -LiteralPath $archivePath -Encoding UTF8
git show "origin/$archiveBranch:docs/ci-history/delete-failed-workflow-runs.ps1" |
    Set-Content -LiteralPath $scriptPath -Encoding UTF8

& $scriptPath -ArchiveJsonPath $archivePath
# پس از بررسی شمارش و تأیید آرشیو:
& $scriptPath -ArchiveJsonPath $archivePath -Delete
```

اسکریپت اگر اجرای ناموفق تازه‌ای خارج از snapshot ببیند، پیش از هر حذف متوقف می‌شود. گزارش حذف یا خطا را کنار فایل آرشیو نگه می‌دارد.
