# راهنمای بازیابی Graphify برای AIOL

ابتدا Git و Python 3.13 و برنامه‌های موردنیاز را نصب کنید. ورود به حساب هر برنامه را جداگانه و از مسیر عادی همان برنامه انجام دهید. نسخهٔ Git تأییدشده باید در مخزن AIOL موجود باشد. مسیرهای مقصد و مخزن را متناسب با رایانه تعیین کنید.

```powershell
$root = 'E:\AIOL-Graphify'
$repo = 'E:\AIOL'
$tool = 'scripts/graphify/recovery/recover.py'
$rev = (Get-Content scripts/graphify/source-receipt.json -Raw | ConvertFrom-Json).source_commit
python $tool detect --root $root
python $tool install --root $root --repo $repo --runtime --clients codex claude
python $tool update --root $root --repo $repo --revision $rev
python $tool verify --root $root --repo $repo --revision $rev
```

برای ثبت یک برنامه فقط نام آن را در `--clients` بیاورید. برای دریافت فهرست برنامه‌های شناسایی‌شده از `detect` استفاده کنید. اگر DeepSeek یا GapGPT راه‌انداز سفارشی دارند، نام آن‌ها را به‌صورت صریح انتخاب کنید. برنامه را با `client.ps1` و مسیر مقصد اجرا کنید. حالت `-Mode Check` مسیر گراف و زمینهٔ مشترک را بررسی می‌کند. الگوی MCP و بررسی آغاز نشست در فایل `clients.json` آمده است.

برای آزمون جداگانه، یک مسیر ریشه و یک `--profile` جداگانه تعیین کنید و `--profile-id isolated` را بفرستید. ابزار فقط مدخل‌های ثبت Graphify را اضافه می‌کند. در صورت تعارض، ابتدا مسیر موجود را بررسی و نسخهٔ قبلی را نگه دارید.

- `backup --root $root` اشاره‌گر گراف و ثبت برنامه را با تاریخ ذخیره می‌کند.
- `repair --root $root --repo $repo --clients claude` ثبت گم‌شدهٔ Claude را بازیابی می‌کند.
- `rollback --root $root --repo $repo --revision <commit> --receipt <sha256>` نسخهٔ تأییدشدهٔ قبلی را دوباره انتخاب می‌کند.
- `select-kit --root $root --version <version>` نسخهٔ قبلی کیت را پس از تطبیق SHA-256 انتخاب می‌کند.
- `verify --root $root --package <version-directory>` هش همهٔ اجزای کیت را کنترل می‌کند.

کلیدهای API، اطلاعات ورود و پایگاه‌های دادهٔ خصوصی را جداگانه نزد ارائه‌دهندهٔ اصلی نگه دارید. جزئیات پیکربندی و نمونهٔ اجرا در [راهنمای انگلیسی](README.md) آمده است.
