# راهنمای شروع روی لپ‌تاپ جدید — Codex، Claude و AIOL

این راهنما فرض می‌کند این دو مورد را در پوشهٔ Downloads ویندوز جدید کپی کرده‌ای:

1. پوشهٔ پروژه: `AI-Operating-Layer-RESTORED`
2. پوشهٔ پشتیبان خصوصی: `AIOL-Private-Backup` که باید داخلش `aiol-skills.zip` باشد.

این بسته تنظیمات حساب و رمزها را منتقل نمی‌کند. در Codex و Claude جداگانه وارد حساب می‌شوی. مراحل را به ترتیب انجام بده و اگر دستوری خطا داد، همان‌جا متوقف شو و متن خطا را نگه دار.

## ۱) مسیرها و فایل‌های لازم را بررسی کن

PowerShell ویندوز را باز کن. برای این راهنما نیازی به Administrator نیست. کل بلوک را paste کن:

```powershell
$ErrorActionPreference = 'Stop'
$project = Join-Path $env:USERPROFILE 'Downloads\AI-Operating-Layer-RESTORED'
$backup = Join-Path $env:USERPROFILE 'Downloads\AIOL-Private-Backup'
$bundle = Join-Path $backup 'aiol-skills.zip'

if (-not (Test-Path -LiteralPath $project -PathType Container)) {
    throw "Project folder not found: $project — مقدار متغیر `$project را با مسیر واقعی عوض کن."
}
if (-not (Test-Path -LiteralPath (Join-Path $project 'scripts\setup\setup-aiol-agents.ps1') -PathType Leaf)) {
    throw 'Setup script is missing. The copied project folder is incomplete or too old.'
}
if (-not (Test-Path -LiteralPath $bundle -PathType Leaf)) {
    throw "Private skill bundle not found: $bundle — مقدار متغیر `$backup را با مسیر واقعی عوض کن."
}

Set-Location $project
Write-Host "Project: $project"
Write-Host "Bundle:  $bundle"
```

اگر ZIP را داخل پوشه‌ای دیگر گذاشته‌ای، فقط `$backup` را اصلاح کن. برای مثال اگر داخل خود Downloads است:

```powershell
$backup = Join-Path $env:USERPROFILE 'Downloads\نام-واقعی-پوشه'
$bundle = Join-Path $backup 'aiol-skills.zip'
```

## ۲) نسخهٔ PowerShell و فایل setup را بررسی کن

```powershell
$PSVersionTable.PSVersion
Get-Content .\scripts\setup\aiol-agent-manifest.json -Raw | ConvertFrom-Json | Select-Object kit_version, platform
```

این راهنما برای Windows PowerShell 5.1 نوشته شده است. اگر اجرای اسکریپت به‌خاطر Execution Policy مسدود شد، فقط برای همین پنجره اجازه بده:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

این فرمان policy دائمی ویندوز را عوض نمی‌کند.

## ۳) ابزارهای پایه را نصب کن

```powershell
Set-Location $project
& .\scripts\setup\setup-aiol-agents.ps1 -InstallTools
```

این مرحله نسخه‌های ثبت‌شدهٔ Git، Node.js، Python، Docker Desktop، uv، Codex CLI، Claude Code، Graphify، Playwright CLI و Bun را نصب می‌کند. ممکن است `winget` پنجرهٔ تأیید نشان دهد؛ درخواست‌های نصب را بخوان و تأیید کن.

اگر نصب‌کننده گفت `node`, `npm`, `uv` یا ابزار دیگری در PATH نیست، PowerShell را ببند و پنجرهٔ تازه باز کن. چون متغیرهای PowerShell در پنجرهٔ تازه باقی نمی‌مانند، مسیرها را دوباره مقداردهی کن و سپس `-InstallTools` را تکرار کن:

```powershell
$project = Join-Path $env:USERPROFILE 'Downloads\AI-Operating-Layer-RESTORED'
$backup = Join-Path $env:USERPROFILE 'Downloads\AIOL-Private-Backup'
$bundle = Join-Path $backup 'aiol-skills.zip'
Set-Location $project
& .\scripts\setup\setup-aiol-agents.ps1 -InstallTools
```

اگر Windows برای Docker Desktop راه‌اندازی مجدد خواست، ویندوز را restart کن و سپس PowerShell را باز کرده و متغیرها را دوباره مقداردهی کن.

## ۴) Claude-Mem را نصب و سالم‌بودنش را بررسی کن

پس از نصب ابزارها و بازکردن PowerShell تازه:

```powershell
$ErrorActionPreference = 'Stop'
$project = Join-Path $env:USERPROFILE 'Downloads\AI-Operating-Layer-RESTORED'
$backup = Join-Path $env:USERPROFILE 'Downloads\AIOL-Private-Backup'
$bundle = Join-Path $backup 'aiol-skills.zip'
Set-Location $project
& .\scripts\setup\setup-aiol-agents.ps1 -InstallClaudeMem
```

نصب‌کننده، Claude-Mem را نصب/ترمیم و worker را اجرا می‌کند و باید از بررسی سلامت نتیجهٔ سالم بگیرد.

## ۵) مهارت‌ها و router خصوصی را بازیابی کن

ابتدا checksum فایل ZIP را با lock داخل پروژه مقایسه کن:

```powershell
$lock = Get-Content .\scripts\setup\aiol-agent-lock.json -Raw | ConvertFrom-Json
$actual = (Get-FileHash -LiteralPath $bundle -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actual -ne $lock.bundle_sha256) { throw 'ZIP checksum mismatch. Do not restore this archive.' }
Write-Host "Bundle checksum OK: $actual"
```

اگر این بررسی موفق بود، بازیابی را اجرا کن:

```powershell
& .\scripts\setup\setup-aiol-agents.ps1 -RestoreSkillBundle -BundlePath $bundle
```

این مرحله مهارت‌های دقیق لپ‌تاپ مبدأ و پوشهٔ محلی `agent-auto-router` را برمی‌گرداند. اگر نصب فعلی مقصد فایلی با محتوای متفاوت داشته باشد، اسکریپت عمداً متوقف می‌شود و آن فایل را overwrite نمی‌کند.

## ۶) نسخه‌ها و hash مهارت‌ها را تأیید کن

```powershell
& .\scripts\setup\setup-aiol-agents.ps1 -VerifyBaseline
```

انتظار می‌رود پیام `PASS: versions and installed skill file hashes match the captured baseline.` را ببینی. این تأیید نصب نرم‌افزار و فایل‌های مهارت را می‌سنجد؛ ورود حساب‌ها، اتصال MCP و تأیید hookها مراحل جداگانه‌اند.

## ۷) وارد حساب Codex و Claude شو

در PowerShell، ورود Codex را شروع کن و دستورالعمل مرورگر/ترمینال را دنبال کن:

```powershell
codex login
```

سپس Claude Code را وارد حساب کن:

```powershell
claude auth login
```

در صورت نیاز، اجرای تعاملی هر برنامه را آزمایش کن:

```powershell
Set-Location $project
codex
```

پس از خروج از Codex، Claude را در همان پوشه شروع کن:

```powershell
Set-Location $project
claude
```

هر دو باید از ریشهٔ پروژه اجرا شوند تا دستورهای `AGENTS.md` و حافظهٔ مرحلهٔ AIOL خوانده شوند.

## ۸) hookها، مهارت‌ها و اتصالات را بررسی کن

1. در Codex دستور `/hooks` را اجرا و hookهای Claude-Mem مورداعتماد را مرور/فعال کن.
2. فهرست مهارت‌های Codex را بررسی کن:

   ```powershell
   npx.cmd --yes skills ls -g -a codex
   ```

3. برای Claude Code، مطمئن شو فولدرهای مهارت زیر `%USERPROFILE%\.claude\skills` موجودند. مهارت‌های مشترک Codex در `%USERPROFILE%\.agents\skills` قرار دارند.
4. Composio/MCP و افزونه‌های حساب‌محور را از رابط رسمی هر عامل دوباره وصل کن. توکن یا فایل login را از لپ‌تاپ قبلی کپی نکن.

### فهرست امکانات ثبت‌شده در baseline فعلی

فهرست زیر از `aiol-agent-lock.json` استخراج شده است: ۳۸ نصب در مسیرهای مختلف، شامل ۳۲ نام مهارت یکتا. این‌ها مهارت‌هایی هستند که در زمان ساخت baseline/ZIP وجود داشته‌اند؛ نصب هر مورد را پس از restore با `-VerifyBaseline` می‌سنجی.

**مهارت‌های Codex در مسیرهای مشترک یا قدیمی**

- AIOL محلی: `aiol-code-review`, `aiol-context-navigator`, `aiol-security-regression`, `aiol-session-handoff`, `aiol-systematic-debugging`
- عمومی/طراحی/تحقیق/محصول: `brandkit`, `copywriting`, `deep-research`, `design-taste-frontend`, `design-taste-frontend-v1`, `find-skills`, `full-output-enforcement`, `gpt-taste`, `high-end-visual-design`, `image-to-code`, `imagegen-frontend-mobile`, `imagegen-frontend-web`, `impeccable`, `industrial-brutalist-ui`, `minimalist-ui`, `obsidian-markdown`, `plan-arbiter`, `playwright`, `redesign-existing-projects`, `schema`, `security-audit`, `seo-audit`, `site-architecture`, `stitch-design-taste`, `graphify`

**مهارت‌های Claude Code ثبت‌شده در baseline**

- `design-taste-frontend`, `find-skills`, `graphify`, `impeccable`, `minimalist-ui`, `playwright-cli`, `redesign-existing-projects`, `security-audit`

**برنامه‌ها و ابزارهای خط فرمان ثبت‌شده در baseline**

- `git`, `node`, `npm`, `python`, `docker`, `docker-desktop`, `codex`, `claude`, `claude-mem`, `uv`, `bun`, `graphify`, `playwright-cli`
- نسخه‌های مبنا در `scripts/setup/aiol-agent-lock.json` هستند؛ خود ZIP نسخهٔ ویندوز یا نشست ورود را شامل نمی‌شود.

**افزونه‌ها، hookها و اتصال‌های وابسته به حساب**

| قابلیت | وضعیت ثبت‌شده | کار لازم روی لپ‌تاپ جدید |
|---|---|---|
| Claude-Mem | نسخهٔ `17.0.2` در lock ثبت است؛ سلامت worker و ۷ hook، گزارش مالک در ۲۰۲۶-۱۱-۲۸ است و داخل lock hash نشده | `-InstallClaudeMem`، سپس در Codex `/hooks` را بازبینی و hookهای مورداعتماد را تأیید کن |
| Codex Claude-Mem plugin | گزارش مالک دستگاه مبدأ: `claude-mem-local` فعال و ورودی marketplace دیگر غیرفعال؛ lock این تنظیم را تأیید نمی‌کند | پس از نصب، فقط یک روش را بازسازی کن و در تنظیمات Codex بررسی کن |
| Superpowers plugin | در manifest به‌عنوان نصب دستی ثبت شده؛ فعال‌بودنش در baseline اثبات نشده | اگر لازم است از `/plugins` در Codex و marketplace رسمی Claude نصب و وضعیت را جداگانه بررسی کن |
| Composio MCP | اتصال نیازمند احراز هویت؛ در baseline نصب/فعال بودنش اثبات نشده | از رابط MCP/plugin رسمی، مجدداً وصل و مجوز حساب را صادر کن |
| Graphify Shared Gateway | repo جداگانهٔ `AIOL-Graphify-Current`، خارج از ZIP مهارت‌ها | پوشهٔ Gateway را نیز منتقل/دریافت کن، مسیرها را بررسی کن و برای update فقط از فرمان‌های gateway استفاده کن |
| `agent-auto-router` | checkout محلی با تغییرات مبدأ داخل ZIP خصوصی، بدون `.git` | ZIP آن را به ریشهٔ پروژه برمی‌گرداند؛ بعد Codex/Claude را restart کن |

### اجرای دوبارهٔ Router و Graphify پس از نصب

Router را از ریشهٔ پروژه اجرا کن؛ برای پیش‌نمایش، `-DryRun` را اضافه کن:

```powershell
Set-Location $project
& .\agent-auto-router\skills\agent-auto-router\scripts\aar.ps1 run "ادامهٔ کار AIOL طبق PROJECT_CURSOR.md" -Profile standard
```

Graphify دو کاربرد جدا دارد:

1. **پرس‌وجو از گراف همین checkout**: این فرمان‌ها فقط دادهٔ محلی گراف را می‌خوانند. ابتدا مسیر فایل را با `Test-Path` تأیید کن؛ Graphify در این پروژه نباید خودش گراف را بازسازی کند.

   ```powershell
   $graph = Join-Path $project 'graphify-repository-wide\graphify-out\graph.json'
   if (-not (Test-Path -LiteralPath $graph -PathType Leaf)) { throw "Local graph not found: $graph" }
   graphify explain "Conversation" --graph $graph
   graphify query "How does knowledge detail load relationships?" --graph $graph
   ```

   در Codex مهارت را با `$graphify` صریح فراخوانی کن و مسیر/پرسش را مشخص کن؛ در Claude Code از `/graphify` استفاده کن. نام دستور مهارت با CLI مستقل `graphify` یکی نیست.

2. **انتشار گراف مشترک Codex/Claude**: این کار از Gateway جداگانهٔ `AIOL-Graphify-Current` انجام می‌شود؛ فقط skill یا CLI محلی به‌تنهایی release مشترک نمی‌سازد. خود پوشهٔ Gateway را از منبع پشتیبان مورداعتماد هم منتقل کن. اگر در مسیر نمونه نیست، مسیر واقعی را در `$gatewayRoot` بگذار. قبل از update ابتدا `status` را ببین؛ update لایهٔ codex را منتشر می‌کند و سپس خروجی `verify` و `status` را کنترل می‌کند:

   ```powershell
   $python = (Get-Command python -ErrorAction Stop).Source
   $gatewayRoot = Join-Path $env:USERPROFILE 'Downloads\AIOL-Workspace\AIOL-Graphify-Current'
   $gateway = Join-Path $gatewayRoot 'model-gateway\tools\AIOL_Shared_Graph_Gateway_v1.py'
   if (-not (Test-Path -LiteralPath $gateway -PathType Leaf)) {
       throw "Shared Graphify Gateway is missing. Restore AIOL-Graphify-Current and set `$gatewayRoot to its path."
   }
   & $python $gateway --root $gatewayRoot status
   if ($LASTEXITCODE -ne 0) { throw 'Could not read Graphify Gateway status.' }
   & $python $gateway --root $gatewayRoot update --agent codex --repo $project --include-tracked
   if ($LASTEXITCODE -ne 0) { throw 'Codex Graphify Gateway update failed.' }
   & $python $gateway --root $gatewayRoot verify
   if ($LASTEXITCODE -ne 0) { throw 'Graphify Gateway verification failed.' }
   & $python $gateway --root $gatewayRoot status
   if ($LASTEXITCODE -ne 0) { throw 'Could not read final Graphify Gateway status.' }
   ```

   برای به‌روزرسانی لایهٔ Claude، `--agent codex` را به `--agent claude` و `$project` را به مسیر checkout کلاد تغییر بده. هیچ‌وقت `graphify-out` مخزن اصلی را مستقیم برای انتشار گراف مشترک دستکاری نکن؛ Gateway باید release را بسازد و فعال کند. روی لپ‌تاپ جدید مسیر مطلق قدیمیِ skill کلاد را مبنا قرار نده؛ مسیر Gateway را با متغیرهای بالا تعیین کن.

### مهارت‌هایی که در baseline/ZIP فعلی پیدا نشدند

این نام‌ها در manifest برای نصب تعریف شده‌اند، اما در lock فعلی ثبت نشده‌اند؛ پس ادعا نکن که ZIP فعلی آن‌ها را دارد: `caveman`, `systematic-debugging`, `test-driven-development`, `verification-before-completion`, `brainstorming`, `writing-plans`, `executing-plans`, `using-superpowers`, `skill-finder`. توجه: `aiol-systematic-debugging` و `systematic-debugging` دو مهارت جدا با نام مشابه‌اند.

اگر این موارد را هم می‌خواهی، ساده‌ترین راه روی لپ‌تاپ مبدأ (یا دستگاهی که قرار است baseline مرجع شود) اجرای `-InstallSkills` است. سپس lock و ZIP جدید بساز. اگر نصب دسته‌جمعی خطا داد، این سه منبع را جداگانه نصب کن:

| منبع | مهارت‌ها | نصب جداگانه |
|---|---|---|
| [JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman) | `caveman` | `npx.cmd --yes skills add JuliusBrussee/caveman --global --agent codex claude-code --yes --skill caveman` |
| [obra/superpowers-skills](https://github.com/obra/superpowers-skills) | `systematic-debugging`, `test-driven-development`, `verification-before-completion`, `brainstorming`, `writing-plans`, `executing-plans`, `using-superpowers` | دستور چندخطی زیر |
| [ckorhonen/claude-skills](https://github.com/ckorhonen/claude-skills) | `skill-finder` | `npx.cmd --yes skills add ckorhonen/claude-skills --global --agent codex claude-code --yes --skill skill-finder` |

```powershell
npx.cmd --yes skills add obra/superpowers-skills --global --agent codex claude-code --yes `
  --skill systematic-debugging `
  --skill test-driven-development `
  --skill verification-before-completion `
  --skill brainstorming `
  --skill writing-plans `
  --skill executing-plans `
  --skill using-superpowers
```

بعد از نصب دستی، برای ساخت baseline مرجع این مراحل را انجام بده:

```powershell
Set-Location $project
# Codex و Claude را ببند و دوباره باز کن؛ مهارت‌ها را فهرست کن.
& .\scripts\setup\setup-aiol-agents.ps1 -CaptureBaseline
& .\scripts\setup\setup-aiol-agents.ps1 -VerifyBaseline
$newBundle = Join-Path $backup 'aiol-skills-updated.zip'
if (Test-Path -LiteralPath $newBundle) { throw 'Choose a new unused ZIP filename; do not delete the previous backup first.' }
& .\scripts\setup\setup-aiol-agents.ps1 -ExportSkillBundle -BundlePath $newBundle
$newHash = (Get-FileHash -LiteralPath $newBundle -Algorithm SHA256).Hash.ToLowerInvariant()
$newLock = Get-Content .\scripts\setup\aiol-agent-lock.json -Raw | ConvertFrom-Json
if ($newHash -ne $newLock.bundle_sha256) { throw 'New ZIP hash mismatch; keep the previous archive.' }
Write-Host "Verified new bundle: $newBundle ($newHash)"
```

ZIP قبلی را تا زمان تأیید ZIP جدید و ساخت یک نسخهٔ پشتیبان دوم نگه دار. `-InstallSkills` آخرین نسخهٔ upstream را نصب می‌کند و ممکن است با hashهای baseline قبلی تفاوت داشته باشد؛ بنابراین lock و ZIP باید با هم از نو ساخته شوند. فهرست منابع و نام‌ها در `scripts/setup/aiol-agent-manifest.json` است.

**محدودیت inventory:** lock مهارت‌ها و نسخهٔ CLIها را دقیق ثبت می‌کند، اما همهٔ تنظیمات شخصی Codex/Claude، فهرست کامل افزونه‌های حسابی و اتصال‌های MCP را صادر نمی‌کند. موارد دستی جدول را پس از ورود حساب، در رابط رسمی هر عامل دوباره بررسی کن؛ این موارد را تا زمان مشاهده و تأیید، «فعال» فرض نکن.

## ۹) از مرحلهٔ فعلی AIOL ادامه بده

فایل مرحلهٔ پروژه را بخوان و وضعیت Git را ثبت کن:

```powershell
Set-Location $project
Get-Content .\docs\ai-context\PROJECT_CURSOR.md
git status --short
git branch --show-current
git rev-parse HEAD
```

پوشهٔ کپی‌شده ممکن است تغییرات commit‌نشده داشته باشد. تا وقتی تغییرات را بررسی نکرده‌ای، `git pull`, `git reset`, `git clean` یا حذف/جایگزینی پوشه را اجرا نکن. اگر بعداً لازم شد شاخه را با GitHub همگام کنی، اول اختلاف commitها و فایل‌های تغییرکرده را بررسی کن.

## ۱۰) بررسی پایانی کوتاه

```powershell
git status --short
Test-Path .\agent-auto-router\skills\agent-auto-router\SKILL.md
Test-Path (Join-Path $env:USERPROFILE '.agents\skills')
Test-Path (Join-Path $env:USERPROFILE '.claude\skills')
```

اگر baseline `PASS` شد، login هر دو عامل انجام شد، hookهای مورداعتماد فعال شدند و فایل router وجود داشت، محیط آمادهٔ ادامهٔ کار AIOL است.

## چیزهایی که با ZIP منتقل نمی‌شوند

- نشست و login حساب‌های Codex/Claude، کلید API، token، cookie و history خصوصی.
- `config.toml`, `settings.json`, `hooks.json` و مجوزهای شخصی. آن‌ها را فقط بعد از بازبینی دستی بازسازی کن.
- پایگاه‌دادهٔ محلی Claude-Mem و احراز هویت Composio/MCP.
- وضعیت Windows، درایورها، Docker/WSL backend و ابزارهای GitHub. این‌ها باید روی Windows جدید جداگانه نصب/تأیید شوند.

## حافظهٔ ادامهٔ پروژه

`docs/ai-context/PROJECT_CURSOR.md` نشانگر کوتاه مرحلهٔ فعلی است؛ `AIOL_MEMORY.md` تصمیم‌ها و الزامات پایدار و `DEBT_REGISTER.md` بدهی‌ها را نگه می‌دارند. این اسناد جای بررسی وضعیت زندهٔ Git و کد را نمی‌گیرند.

## پیوندهای رسمی ورود

- Codex CLI: [راهنمای ورود با حساب ChatGPT](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)
- Claude Code: [راهنمای نصب و ورود در Windows](https://code.claude.com/docs/en/setup)

