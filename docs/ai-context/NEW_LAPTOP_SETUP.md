# راه‌اندازی Codex و Claude روی لپ‌تاپ جدید

این راهنما کیت بازسازی نسخه‌دار AIOL را توضیح می‌دهد؛ نسخهٔ نصب ابزارها از manifest می‌آید، baseline واقعی لپ‌تاپ مبدأ در lock ثبت می‌شود و محتوای skillهای شخصی در یک آرشیو جداگانه قابل‌انتقال است. فایل‌های ورود، نشست‌ها، کلیدهای API و پایگاه‌دادهٔ محلی منتقل نمی‌شوند.

برای دستورهای فارسیِ کاملاً مرحله‌به‌مرحله و فهرست اسمی مهارت‌ها/افزونه‌ها، از [راهنمای شروع لپ‌تاپ جدید](START_HERE_NEW_LAPTOP_FA.md) استفاده کن.

## روش استفاده

از PowerShell تازه و در پوشهٔ ریشهٔ مخزن:

```powershell
Set-Location 'C:\مسیر\AI-Operating-Layer-RESTORED'
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup\setup-aiol-agents.ps1
```

manifest یگانه در `scripts/setup/aiol-agent-manifest.json` است. اجرای پیش‌فرض فقط audit می‌کند. روی لپ‌تاپ فعلی/مبدأ، اول نسخه‌ها و hash مهارت‌ها را ثبت کن:

```powershell
.\scripts\setup\setup-aiol-agents.ps1 -CaptureBaseline
.\scripts\setup\setup-aiol-agents.ps1 -VerifyBaseline
```

پس از مرور lock، آن را همراه manifest و installer در Git نگه دارید. ابتدا مسیر پشتیبان خصوصی را بسازید؛ مثال زیر از پوشه‌ای در پروفایل فعلی استفاده می‌کند و به وجود درایو `E:` فرضی وابسته نیست. سپس آرشیو skillها را بسازید و checksum خروجی را با lock مقایسه کنید:

```powershell
$backup = Join-Path $env:USERPROFILE 'AIOL-Private-Backup'
New-Item -ItemType Directory -Path $backup -Force | Out-Null
$bundle = Join-Path $backup 'aiol-skills.zip'
.\scripts\setup\setup-aiol-agents.ps1 -ExportSkillBundle `
  -BundlePath $bundle
$actual = (Get-FileHash $bundle -Algorithm SHA256).Hash.ToLowerInvariant()
$lock = Get-Content .\scripts\setup\aiol-agent-lock.json -Raw | ConvertFrom-Json
if ($actual -ne $lock.bundle_sha256) { throw 'Bundle checksum does not match setup lock.' }
Write-Host "Verified bundle SHA-256: $actual"
```

پس از بررسی checksum، آن را به یک فضای خصوصی رمزگذاری‌شده یا دیسک پشتیبان منتقل کنید. مسیر داخل پروفایل کاربر فقط مثال محلی است و جای نسخهٔ دوم/خارجی پشتیبان را نمی‌گیرد.

روی لپ‌تاپ جدید، مخزن و همان bundle را دریافت کنید. سپس:

```powershell
.\scripts\setup\setup-aiol-agents.ps1 -InstallTools
```

اگر package manager اعلام کرد ابزار هنوز در PATH نیست، PowerShell تازه باز کنید و فرمان را دوباره اجرا کنید. نسخه‌های lock شده برای نصب استفاده می‌شوند؛ اگر منبع بسته آن نسخه را نداشته باشد، نصب با خطا متوقف می‌شود و نسخهٔ جدیدتر بی‌صدا جایگزین نمی‌شود. سپس Claude-Mem را نصب و بررسی کنید:

```powershell
.\scripts\setup\setup-aiol-agents.ps1 -InstallClaudeMem
```

بعد آرشیو skillها و router را restore و نسخه‌ها را بررسی کنید:

```powershell
.\scripts\setup\setup-aiol-agents.ps1 -RestoreSkillBundle `
  -BundlePath 'E:\AIOL-Private-Backup\aiol-skills.zip'
.\scripts\setup\setup-aiol-agents.ps1 -VerifyBaseline
```

اگر می‌خواهید مهارت‌ها را به‌جای آرشیو از آخرین نسخهٔ upstream نصب کنید، از `-InstallSkills` استفاده کنید؛ بعد `-VerifyBaseline` تغییر hashها را مشخص می‌کند.

برای ساخت نصب اولیه بدون lock فقط وقتی استفاده کنید که baseline مبدأ در دسترس نیست؛ در آن حالت نسخه‌های جاری نصب می‌شوند و نتیجه باید با `-CaptureBaseline` بازبینی و ثبت شود:

برای بازسازی skillها از sourceهای جاری upstream:

```powershell
.\scripts\setup\setup-aiol-agents.ps1 -InstallSkills
```

برای نصب/ترمیم حافظهٔ مشترک Claude-Mem (اختیاری):

```powershell
.\scripts\setup\setup-aiol-agents.ps1 -InstallClaudeMem
```

این گزینه install، repair، start و doctor را اجرا می‌کند و اگر doctor سلامت worker را تأیید نکند با خطا متوقف می‌شود. اگر Codex پیام داد Hookها نیاز به تأیید دارند، در Codex دستور `/hooks` را بازبینی و Hookهای مورداعتماد را فعال کنید.

## چیزهایی که عمداً در bundle نیستند

1. Windows Update، درایورها، Secure Boot و رمزگذاری BitLocker را جدا مدیریت کنید؛ این موارد سیستم‌عامل/سخت‌افزار هستند، نه ابزارهای AIOL.
2. bundle فقط مهارت‌ها را جابه‌جا می‌کند. فایل‌های Codex/Claude settings را پس از بررسی دستی از یک backup رمزگذاری‌شده بازسازی کنید؛ اسکریپت عمداً configهای حسابی را overwrite نمی‌کند.
3. ورود به حساب Codex و Claude را روی دستگاه تازه انجام دهید. `.codex/auth.json`, tokenها، API keyها، sessionها و پایگاه Claude-Mem را منتقل نکنید.
4. افزونهٔ Superpowers را از `/plugins` در Codex و marketplace رسمی Claude نصب کنید. Claude-Mem را با `-InstallClaudeMem` نصب و `doctor` را سالم کنید. Composio MCP نیاز به اتصال و اجازهٔ حساب دارد.
5. Graphify Gateway یک dependency جداگانه است. repo را از منبع معتبر clone کنید، مسیرها را با لپ‌تاپ تازه سازگار کنید و فقط با gateway update/verify/status کار کنید.
6. پس از setup، Codex و Claude را restart کنید، `/hooks` را برای hookهای تأییدنشده بررسی کنید و `-VerifyBaseline` را اجرا کنید.
7. `agent-auto-router/` یک checkout جدا با تغییرات محلی است؛ private bundle آن را بدون `.git` بسته‌بندی می‌کند. بدون انتقال همان bundle، مسیر اجباری router در clone تازه موجود نیست.

### Graphify مشترک بین عامل‌ها

Graphify CLI و skill، Graphify مشترک چندعامل را به‌تنهایی بازسازی نمی‌کنند. مخزن Gateway (`AIOL-Graphify-Current`) را از منبع مورداعتمادش دریافت کنید، مسیرهای ثبت‌شده را برای دستگاه جدید تنظیم کنید و فقط از Gateway برای انتشار استفاده کنید. از ساخت مستقیم در `graphify-out` مخزن اصلی خودداری کنید:

```powershell
$python = (Get-Command python).Source
$root = 'C:\مسیر\AIOL-Graphify-Current'
$gw = Join-Path $root 'model-gateway\tools\AIOL_Shared_Graph_Gateway_v1.py'
$repo = (Get-Location).Path
& $python $gw --root $root update --agent codex --repo $repo --include-tracked
if ($LASTEXITCODE -ne 0) { throw 'Graphify update failed' }
& $python $gw --root $root verify
if ($LASTEXITCODE -ne 0) { throw 'Graphify verification failed' }
& $python $gw --root $root status
```

برای لایهٔ Claude، `--agent codex` را به `--agent claude` و مسیر repository را به clone مخصوص Claude تغییر دهید. شناسهٔ release را از خروجی `status` ثبت کنید.

### موردی که باید پیش از تعویض لپ‌تاپ تعیین تکلیف شود

`agent-auto-router/` یک checkout جدا با تغییرات محلی است و در Git اصلی AIOL ثبت نشده. `-ExportSkillBundle` آن را بدون پوشهٔ `.git` بسته‌بندی می‌کند و commit مبدأ و hash محتوا را در manifest آرشیو ثبت می‌کند. حتماً همین bundle خصوصی را همراه lock نگه دارید؛ بدون آن دستور router از clone تازه قابل اجرا نیست.

## مهارت‌های تحت پوشش

manifest و lock نسخه‌ها را کنترل می‌کنند؛ bundle خصوصی همهٔ فایل‌های skill و checkout محلی router را حفظ و هنگام restore با hash تطبیق می‌دهد. پوشهٔ `.git` router در bundle نیست؛ commit مبدأ در bundle manifest ثبت می‌شود. manifest شامل skillهای Codex مشاهده‌شده، sourceهای upstream، Caveman، مهارت‌های منتخب Superpowers، `skill-finder`، Playwright CLI، Graphify، Claude-Mem و موارد دستی مثل Composio است.

## تنظیمات و داده‌هایی که نباید کپی شوند

- فایل‌های `config.toml`, `settings.json`, `hooks.json` را فقط پس از بازبینی دستی و حذف اسرار منتقل کنید. اسکریپت فعلی تنظیمات شخصی را روی فایل‌های مقصد overwrite نمی‌کند.
- هرگز `.codex/auth.json`, فایل‌های token، متغیرهای API key، تاریخچهٔ خصوصی، پایگاه‌دادهٔ claude-mem یا کل پوشهٔ session را در Git یا فضای عمومی قرار ندهید.
- بعد از login، افزونه‌ها و MCPها را از داخل رابط رسمی عامل نصب/تأیید کنید. برای Composio ورود و اتصال حساب نیاز است.
- برای هر ابزار یا skill جدید، manifest را اصلاح کنید، handler نصب را در صورت نیاز به‌روز کنید، baseline تازه capture/verify کنید و تغییرات را با هم commit کنید. این نگهداری داخل `AGENTS.md` نیز الزام شده است.

## حافظهٔ مراحل AIOL

مرجع ادامهٔ کوتاه و مشترک Codex/Claude: [`PROJECT_CURSOR.md`](PROJECT_CURSOR.md). این فایل باید پس از هر گام مهم به‌روز شود. حافظهٔ بلندمدت و تصمیم‌ها در `AIOL_MEMORY.md` و بدهی‌ها در `DEBT_REGISTER.md` می‌مانند. در شروع هر نشست، Cursor، وضعیت زندهٔ Git و فقط اسناد مرتبط خوانده شوند؛ هیچ checkpoint قدیمی به‌تنهایی مبنای تصمیم نیست.

## منابع رسمی

- [OpenAI Codex CLI quickstart](https://developers.openai.com/codex/cli)
- [Anthropic Claude Code on Windows](https://code.claude.com/docs/en/setup)
- [Vercel Skills CLI](https://github.com/vercel-labs/skills)
- [Playwright CLI skill installation](https://playwright.dev/agent-cli/installation)
- [Graphify](https://github.com/Graphify-Labs/graphify)
- [Superpowers](https://github.com/obra/superpowers)
- [Caveman](https://github.com/JuliusBrussee/caveman)
- [Claude-Mem](https://github.com/thedotmack/claude-mem)
