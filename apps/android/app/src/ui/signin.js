// Sign-in screen. Two methods, both already used by AIOL: an emailed six-digit code (default) and a password.
// Nothing about the session is decided here; the server's answer is shown as it is written.
import { h } from './dom.js';
import { icon } from './icons.js';
import { ErrorKind } from '../core/errors.js';

export function signInView({ t, session, links, openLink, recoveryUrl, onSignedIn, terms, onPreview }) {
  let mode = 'code';
  let sent = false;
  let busy = false;
  const status = h('p', { class: 'subtle', role: 'status' });
  const error = h('p', { class: 'error-text', role: 'alert' });
  const email = h('input', { type: 'email', id: 'si-email', autocomplete: 'username', required: true, inputmode: 'email' });
  const organization = h('input', { type: 'text', id: 'si-organization', autocomplete: 'organization', required: true, maxlength: '200' });
  const ownerName = h('input', { type: 'text', id: 'si-owner-name', autocomplete: 'name', required: true, maxlength: '200' });
  const code = h('input', { type: 'text', id: 'si-code', autocomplete: 'one-time-code', inputmode: 'numeric',
                            pattern: '[0-9]{6}', maxlength: '6' });
  const signupCode = h('input', { type: 'text', id: 'si-signup-code', autocomplete: 'one-time-code', inputmode: 'numeric',
                                 pattern: '[0-9]{8}', maxlength: '8' });
  const password = h('input', { type: 'password', id: 'si-password', autocomplete: 'current-password' });
  const codeRow = h('div', { hidden: true }, h('label', { for: 'si-code', text: t('signin.code') }), code);
  const visibility = h('button', { type: 'button', class: 'btn', 'aria-controls': 'si-password',
    'aria-pressed': 'false', text: t('signin.show_password') });
  visibility.addEventListener('click', () => {
    const show = password.type === 'password';
    password.type = show ? 'text' : 'password';
    visibility.setAttribute('aria-pressed', String(show));
  });
  const pwRow = h('div', { hidden: true }, h('label', { for: 'si-password', text: t('signin.password') }),
    h('div', { class: 'signin__password' }, password, visibility),
    recoveryUrl ? h('button', { class: 'linkish', type: 'button',
      onclick: () => openLink(recoveryUrl), text: t('signin.forgot_password') }) : null);
  const orgRow = h('div', { hidden: true }, h('label', { for: 'si-organization', text: t('signup.organization') }), organization);
  const ownerRow = h('div', { hidden: true }, h('label', { for: 'si-owner-name', text: t('signup.owner_name') }), ownerName);
  const signupCodeRow = h('div', { hidden: true }, h('label', { for: 'si-signup-code', text: t('signup.code') }), signupCode);
  const primaryLabel = h('span');
  const primary = h('button', { class: 'btn btn--primary signin__primary', type: 'submit' },
    primaryLabel, h('span', { class: 'signin__spinner', 'aria-hidden': 'true' }));
  // ADR-139: one tick accepts the Terms of Use and the Privacy Policy — which include installation verification —
  // and is recorded by AI Core as the user's consent. Nothing else is asked later.
  const accept = h('input', { type: 'checkbox', id: 'si-terms', required: true });
  const doc = (key, label) => (links[key]
    ? h('button', { class: 'linkish', type: 'button', onclick: () => openLink(links[key]) }, t(label))
    : h('span', { text: t(label) }));
  const termsRow = h('div', { class: 'signin__terms' },
    h('label', { class: 'switch', for: 'si-terms' }, accept,
      h('span', {}, t('signin.terms_before'), ' ', doc('terms', 'settings.terms'), ' ', t('signin.terms_and'), ' ',
        doc('privacy', 'settings.legal'), t('signin.terms_after'))),
    h('p', { class: 'subtle', id: 'si-terms-note', text: t('signin.terms_note', { version: terms?.version ?? '' }) }));
  accept.setAttribute('aria-describedby', 'si-terms-note');
  const toggle = h('button', { class: 'linkish', type: 'button' });
  const signupToggle = h('button', { class: 'linkish', type: 'button' });
  const title = h('h1', { id: 'si-title', text: t('signin.title') });
  const intro = h('p', { class: 'signin__intro' });

  const render = () => {
    codeRow.hidden = !(mode === 'code' && sent);
    pwRow.hidden = mode !== 'password';
    orgRow.hidden = mode !== 'signup' || sent;
    ownerRow.hidden = mode !== 'signup' || sent;
    signupCodeRow.hidden = mode !== 'signup' || !sent;
    title.textContent = mode === 'signup' ? t('signup.title') : t('signin.title');
    intro.textContent = t(mode === 'signup' ? (sent ? 'signin.intro_signup_code' : 'signin.intro_signup')
      : mode === 'password' ? 'signin.intro_password' : sent ? 'signin.intro_verify' : 'signin.intro_email');
    primaryLabel.textContent = mode === 'signup' ? (sent ? t('signup.complete') : t('signup.send_code'))
      : mode === 'code' && !sent ? t('signin.send_code') : t('signin.verify');
    toggle.hidden = mode === 'signup';
    toggle.textContent = mode === 'code' ? t('signin.use_password') : t('signin.use_code');
    signupToggle.textContent = mode === 'signup' ? t('signup.use_signin') : t('signup.create_account');
  };

  toggle.addEventListener('click', () => {
    mode = mode === 'password' ? 'code' : 'password';
    sent = false;
    password.value = '';
    password.type = 'password';
    visibility.setAttribute('aria-pressed', 'false');
    error.textContent = '';
    status.textContent = '';
    render();
  });
  signupToggle.addEventListener('click', () => {
    mode = mode === 'signup' ? 'code' : 'signup';
    sent = false;
    password.value = '';
    password.type = 'password';
    visibility.setAttribute('aria-pressed', 'false');
    error.textContent = '';
    status.textContent = '';
    render();
  });

  const form = h('form', { class: 'signin__card', novalidate: true, 'aria-labelledby': 'si-title' },
    h('header', { class: 'signin__heading' }, title, intro),
    h('div', {}, h('label', { for: 'si-email', text: t('signin.email') }), email),
    codeRow, pwRow, orgRow, ownerRow, signupCodeRow, termsRow, primary,
    h('div', { class: 'signin__feedback' }, status, error), toggle, signupToggle,
    h('nav', { class: 'signin__links' },
      h('button', { class: 'linkish', type: 'button', onclick: onPreview }, t('preview.open')),
      ...[['help', 'menu.help'], ['privacy', 'settings.legal'], ['terms', 'settings.terms']]
        .filter(([k]) => links[k])
        .map(([k, label]) => h('button', { class: 'linkish', type: 'button', onclick: () => openLink(links[k]) },
                                t(label), ' ', icon('action-external')))));

  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (busy) return;
    error.textContent = '';
    status.textContent = '';
    const address = email.value.trim();
    const invalid = !address || !email.checkValidity() ? [email, 'signin.invalid_email']
      : mode === 'password' && !password.value ? [password, 'signin.required_password']
      : mode === 'code' && sent && !/^[0-9]{6}$/.test(code.value) ? [code, 'signin.invalid_code']
      : mode === 'signup' && sent && !/^[0-9]{8}$/.test(signupCode.value) ? [signupCode, 'signin.invalid_code']
      : mode === 'signup' && !sent && !organization.value.trim() ? [organization, 'signin.required_field']
      : mode === 'signup' && !sent && !ownerName.value.trim() ? [ownerName, 'signin.required_field']
      : (sent || mode === 'password') && !accept.checked ? [accept, 'signin.terms_required'] : null;
    if (invalid) {
      const [field, message] = invalid;
      error.textContent = t(message);
      field.focus();
      return;
    }
    busy = primary.disabled = toggle.disabled = signupToggle.disabled = true;
    primary.setAttribute('aria-busy', 'true');
    status.textContent = t('signin.submitting');
    try {
      if (mode === 'signup' && !sent) {
        await session.requestSignup({ email: email.value.trim(), organizationName: organization.value.trim(), ownerName: ownerName.value.trim() });
        sent = true;
        status.textContent = t('signup.code_sent', { email: email.value.trim() });
        render();
        signupCode.focus();
      } else if (mode === 'code' && !sent) {
        await session.requestCode(email.value.trim());
        sent = true;
        status.textContent = t('signin.code_sent', { email: email.value.trim() });
        render();
        code.focus();
      } else {
        const consent = { acceptTerms: true, termsVersion: terms?.version };
        if (mode === 'signup') {
          await session.verifySignup({ email: email.value.trim(), code: signupCode.value.trim(), ...consent });
        } else {
          await session.signIn(mode === 'code'
            ? { email: email.value.trim(), code: code.value.trim(), ...consent }
            : { email: email.value.trim(), password: password.value, ...consent });
        }
        password.value = '';
        status.textContent = t('signin.success');
        await onSignedIn();
      }
    } catch (err) {
      status.textContent = '';
      const messages = {
        [ErrorKind.NETWORK]: 'signin.network', [ErrorKind.TIMEOUT]: 'signin.timeout',
        [ErrorKind.SERVER_RETRYABLE]: 'signin.unavailable', [ErrorKind.SERVER]: 'signin.unavailable',
        [ErrorKind.RATE_LIMITED]: 'signin.rate_limited',
      };
      error.textContent = t(messages[err?.kind] ?? (mode === 'password' && err?.kind === ErrorKind.UNAUTHORIZED
        ? 'signin.invalid_credentials' : 'signin.failure'));
    } finally {
      busy = primary.disabled = toggle.disabled = signupToggle.disabled = false;
      primary.removeAttribute('aria-busy');
    }
  });

  render();
  return h('main', { class: 'signin' }, h('div', { class: 'signin__layout' },
    h('div', { class: 'signin__brand' },
      h('img', { src: './brand/aiol-logo.svg', alt: '', width: 100, height: 100 }),
      h('p', { class: 'signin__wordmark', text: 'AI Operating Layer' })),
    form));
}
