(() => {
  const screen = document.getElementById('screen-login-code');
  const login = document.querySelector('#screen-login .auth-form');
  const emailInput = document.getElementById('login-email');
  const group = screen.querySelector('.otp-boxes');
  const verify = screen.querySelector('#otp-verify-btn');
  const resend = screen.querySelector('#otp-resend-btn');
  const clock = screen.querySelector('#otp29-clock');
  const time = screen.querySelector('#otp29-time');
  const progress = screen.querySelector('#otp29-ring');
  const message = screen.querySelector('#otp-message');
  const allBoxes = [...group.querySelectorAll('.otp-box')];
  const signupBoxes = [6, 7].map(index => {
    const box = allBoxes[1].cloneNode();
    box.dataset.otpIndex = String(index);
    return box;
  });
  let step = null;
  let interval;
  let busy = false;

  const fa = () => document.documentElement.lang === 'fa';
  const tr = (en, persian) => fa() ? persian : en;
  const auth = () => window.AIOL_AUTH_SESSION;
  const recoveryLink = document.getElementById('login-password-recovery');
  if (recoveryLink && auth()?.passwordRecoveryUrl) {
    recoveryLink.href = auth().passwordRecoveryUrl();
    recoveryLink.textContent = tr('Recover your password', 'بازیابی گذرواژه');
    recoveryLink.hidden = false;
  }
  const boxes = () => [...group.querySelectorAll('.otp-box')];
  const digits = value => value.replace(/[۰-۹٠-٩]/g, digit => String(digit.charCodeAt(0) & 15));

  function say(text, tone = 'info') {
    message.textContent = text;
    message.className = 'otp-message otp-message--' + tone;
  }

  function tick() {
    const remaining = step ? Math.max(0, step.deadline - Date.now()) : 0;
    const canVerify = remaining > 0 && step.attempts > 0;
    const seconds = Math.ceil(remaining / 1000);
    const ratio = step ? remaining / step.duration : 0;
    time.textContent = String(Math.floor(seconds / 60)).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0');
    progress.style.transform = 'scaleX(' + ratio + ')';
    const hue = ratio > 2 / 3 ? 145 : ratio > 1 / 3 ? 49 : 0;
    progress.style.backgroundColor = 'hsl(' + hue + ',75%,var(--otp29-lightness,48%))';
    clock.classList.toggle('otp29-hidden', !canVerify);
    resend.classList.toggle('otp29-hidden', !step || canVerify);
    verify.disabled = busy || !canVerify;
    resend.disabled = busy || !step || canVerify;
    boxes().forEach(box => { box.disabled = busy || !canVerify; });
    if (!canVerify) clearInterval(interval);
  }

  function openStep(kind, email, receipt) {
    const count = kind === 'signup' ? 8 : 6;
    if (kind === 'signup') group.append(...signupBoxes);
    else signupBoxes.forEach(box => box.remove());
    group.dataset.digits = String(count);
    group.setAttribute('aria-label', tr(count + '-digit verification code', 'کد تأیید ' + count + ' رقمی'));
    boxes().forEach((box, index) => {
      box.value = '';
      box.setAttribute('aria-label', tr('Digit ' + (index + 1) + ' of ' + count, 'رقم ' + (index + 1) + ' از ' + count));
    });
    screen.querySelector('#login-code-email').textContent = email;
    screen.querySelector('#otp-instruction').textContent =
      tr('Enter the ' + count + '-digit code we sent to', 'کد ' + count + ' رقمی فرستاده‌شده به این نشانی را وارد کنید:');
    screen.querySelector('#otp29-clock small').textContent = tr('CODE EXPIRES IN', 'زمان باقی‌مانده تا انقضا');
    verify.firstElementChild.textContent = tr('Verify and continue', 'تأیید و ادامه');
    resend.textContent = tr('Resend code', 'ارسال دوبارهٔ کد');
    const duration = Number(receipt.expires_in_seconds) * 1000;
    step = { kind, email, duration, deadline: Date.now() + duration, attempts: Number(receipt.max_attempts) };
    location.hash = '#screen-login-code';
    clearInterval(interval);
    interval = setInterval(tick, 100);
    tick();
    requestAnimationFrame(() => { if (!busy) boxes()[0].focus(); });
  }

  window.AIOL_OPEN_CODE_STEP = openStep;

  login.addEventListener('submit', async event => {
    event.preventDefault();
    const email = emailInput.value.trim();
    if (!email || !emailInput.checkValidity()) return;
    const service = auth();
    const send = login.querySelector('button[type="submit"]');
    const status = login.querySelector('#login-code-status');
    if (send.disabled) return;
    if (!service?.isConfigured()) {
      status.textContent = tr('The sign-in service is unavailable.', 'سرویس ورود در دسترس نیست.');
      return;
    }
    send.disabled = true;
    status.textContent = '';
    try {
      const receipt = await service.requestLoginCode(email);
      openStep('login', email, receipt);
      say(tr('If this address has an account, a code is on its way.', 'اگر این نشانی حساب داشته باشد، کد برای آن ارسال می‌شود.'));
    } catch (error) {
      status.textContent = error.message || tr('The code could not be requested.', 'درخواست کد انجام نشد.');
    } finally {
      send.disabled = false;
    }
  });

  login.querySelector('.auth-btn--google')?.addEventListener('click', () => {
    login.querySelector('#login-code-status').textContent =
      tr('Use email sign-in.', 'از ورود با ایمیل استفاده کنید.');
  });

  resend.addEventListener('click', async () => {
    if (!step || busy || resend.disabled) return;
    busy = true;
    tick();
    try {
      const receipt = await auth().resendCode();
      openStep(step.kind, step.email, receipt);
      say(tr('If eligible, a new code is on its way.', 'در صورت واجد شرایط بودن، کد جدید ارسال می‌شود.'));
    } catch (error) {
      say(error.message || tr('A new code could not be requested.', 'درخواست کد جدید انجام نشد.'), 'error');
    } finally {
      busy = false;
      tick();
    }
  });

  async function submitCode() {
    if (!step || busy || location.hash !== '#screen-login-code') return;
    tick();
    if (verify.disabled) return;
    const active = step;
    const code = boxes().map(box => box.value).join('');
    if (code.length !== boxes().length || !/^[0-9]+$/.test(code)) {
      say(tr('Enter all digits of the code.', 'همهٔ رقم‌های کد را وارد کنید.'), 'error');
      return;
    }
    busy = true;
    boxes().forEach(box => { box.value = ''; });
    tick();
    say(tr('Checking your code…', 'در حال بررسی کد…'));
    try {
      if (active.kind === 'signup') await auth().verifySignupCode(active.email, code);
      else await auth().verifyLoginCode(code);
      step = null;
      say(tr('Signed in. Opening your workspace…', 'ورود موفق بود. فضای کاری شما باز می‌شود…'), 'success');
    } catch (error) {
      if (error.status === 401) active.attempts--;
      if (error.status === 410) active.deadline = 0;
      say(error.message || tr('The code is invalid or expired.', 'کد نامعتبر است یا منقضی شده است.'), 'error');
    } finally {
      busy = false;
      tick();
      if (step && location.hash === '#screen-login-code') (verify.disabled ? resend : boxes()[0]).focus();
    }
  }

  verify.addEventListener('click', submitCode);
  group.addEventListener('input', event => {
    const inputs = boxes();
    const index = inputs.indexOf(event.target);
    if (index < 0) return;
    const value = digits(event.target.value).replace(/[^0-9]/g, '');
    if (value.length === inputs.length) {
      inputs.forEach((box, position) => { box.value = value[position]; });
      inputs.at(-1).focus();
      return;
    }
    event.target.value = value.slice(0, 1);
    if (event.target.value) inputs[index + 1]?.focus();
    if (inputs.every(box => box.value)) submitCode();
  });
  group.addEventListener('keydown', event => {
    const inputs = boxes();
    const index = inputs.indexOf(event.target);
    if (index < 0) return;
    if (event.key === 'Enter') { event.preventDefault(); submitCode(); }
    if (event.key === 'Backspace' && !event.target.value) inputs[index - 1]?.focus();
    if (event.key === 'ArrowLeft') inputs[index - 1]?.focus();
    if (event.key === 'ArrowRight') inputs[index + 1]?.focus();
  });
  group.addEventListener('paste', event => {
    event.preventDefault();
    const value = digits(event.clipboardData.getData('text')).trim().replace(/[\s-]/g, '');
    const inputs = boxes();
    if (!/^[0-9]+$/.test(value) || value.length > inputs.length) return;
    const start = value.length === inputs.length ? 0 : Math.max(0, inputs.indexOf(event.target));
    const end = Math.min(start + value.length, inputs.length);
    for (let index = start; index < end; index++) inputs[index].value = value[index - start];
    inputs[Math.min(end, inputs.length - 1)].focus();
  });
})();
