"""Public password recovery. A reset secret is sent only to the account email."""
from __future__ import annotations

import secrets

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal, get_db
from app.models.user import User
from app.security.client_ip import client_ip
from app.services import password_reset_service

router = APIRouter(prefix="/auth/password-reset", tags=["auth"])


class RecoveryRequest(BaseModel):
    email: EmailStr


class RecoveryConfirm(BaseModel):
    token: str = Field(min_length=40, max_length=80)
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def bcrypt_limit(cls, password: str) -> str:
        if len(password.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 UTF-8 bytes")
        return password


_PAGE = """<!doctype html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>بازیابی گذرواژه · AI Operating Layer</title>
<style nonce="__NONCE__">
  :root{color-scheme:dark;font-family:system-ui,-apple-system,sans-serif;background:#0d1421;color:#eef3fb}
  body{min-height:100vh;display:grid;place-items:center;margin:0;padding:1rem;box-sizing:border-box}
  main{width:min(100%,28rem);padding:2rem;border:1px solid #42506a;border-radius:1.2rem;background:#182339;box-sizing:border-box}
  h1{font-size:1.55rem;line-height:1.5;margin:0 0 .5rem}p{line-height:1.8;color:#c5d2e8}
  form{display:grid;gap:1rem}form[hidden]{display:none}label{display:grid;gap:.45rem}input{font:inherit;padding:.8rem;border-radius:.65rem;border:1px solid #7789a9;background:#101b2c;color:#fff}
  button{font:inherit;padding:.85rem 1rem;border:0;border-radius:.65rem;background:#76b8fa;color:#071526;cursor:pointer;font-weight:700}
  button:disabled{opacity:.6;cursor:wait}a{color:#92cbff}#result{min-height:1.5rem}
</style></head><body><main><h1>بازیابی گذرواژه</h1>
<form id="request" hidden><label>ایمیل حساب<input id="email" type="email" autocomplete="email" required></label>
<button type="submit">ارسال لینک بازیابی</button></form>
<p id="reset-intro">گذرواژهٔ تازه را تعیین کنید. پس از ثبت، ورودهای قبلی این حساب پایان می‌یابند.</p>
<form id="reset"><label>گذرواژهٔ تازه (حداقل ۸ نویسه)<input id="password" type="password" autocomplete="new-password" minlength="8" maxlength="128" required></label>
<label>تکرار گذرواژه<input id="confirm" type="password" autocomplete="new-password" minlength="8" maxlength="128" required></label>
<button id="submit" type="submit">ثبت گذرواژه</button></form>
<p id="result" role="status" aria-live="polite"></p><p><a href="/">بازگشت به سایت</a></p></main>
<script nonce="__NONCE__">
  (function(){'use strict';var params=new URLSearchParams(location.hash.slice(1)),token=params.get('token')||'';
    history.replaceState(null,'',location.pathname+location.search);
    var form=document.getElementById('reset'),result=document.getElementById('result'),button=document.getElementById('submit');
    var path=location.pathname;
    if(path.endsWith('/'))path=path.slice(0,-1);
    if(!token){
      form.hidden=true;document.getElementById('reset-intro').hidden=true;
      var requestForm=document.getElementById('request'),requestButton=requestForm.querySelector('button');
      requestForm.hidden=false;
      requestForm.addEventListener('submit',async function(event){
        event.preventDefault();requestButton.disabled=true;result.textContent='';
        try{
          var response=await fetch(path+'/request',{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({email:document.getElementById('email').value.trim()}),credentials:'omit',cache:'no-store'});
          if(!response.ok)throw new Error();
          result.textContent='اگر حسابی با این ایمیل وجود داشته باشد، لینک بازیابی ارسال می‌شود.';
        }catch{result.textContent='درخواست ارسال نشد. کمی بعد دوباره تلاش کنید.';}
        finally{requestButton.disabled=false;}
      });
      return;
    }
    form.addEventListener('submit',function(event){event.preventDefault();var password=document.getElementById('password').value;
      if(password!==document.getElementById('confirm').value){result.textContent='دو گذرواژه یکسان نیستند.';return;}
      if(new TextEncoder().encode(password).length>72){result.textContent='گذرواژه نباید بیش از ۷۲ بایت باشد.';return;}
      button.disabled=true;result.textContent='در حال ثبت…';
      fetch(path+'/confirm',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({token:token,new_password:password}),credentials:'omit',cache:'no-store'})
        .then(function(response){if(!response.ok)throw new Error('لینک منقضی یا استفاده شده است، یا گذرواژه پذیرفته نشد.');
          token='';form.reset();form.hidden=true;result.textContent='گذرواژه ثبت شد. اکنون می‌توانید وارد شوید.';})
        .catch(function(error){result.textContent=error.message;})
        .finally(function(){button.disabled=false;});
    });
  })();
</script></body></html>"""


@router.get("", response_class=HTMLResponse)
def reset_form() -> HTMLResponse:
    nonce = secrets.token_urlsafe(24)
    return HTMLResponse(_PAGE.replace("__NONCE__", nonce), headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": ("default-src 'none'; script-src 'nonce-" + nonce +
                                    "'; style-src 'nonce-" + nonce +
                                    "'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"),
    })


def _deliver_if_registered(email: str) -> None:
    # Look up the account only after the public response, so account existence and SMTP latency
    # cannot be inferred from its status or response time. Per-account throttling is in issue().
    with SessionLocal() as db:
        user = db.scalar(select(User).where(func.lower(User.email) == email))
        if user is not None:
            password_reset_service.issue(db, user)


@router.post("/request", status_code=202)
def request_recovery(payload: RecoveryRequest, request: Request, background: BackgroundTasks) -> dict:
    from app.security.rate_limit import check_rate_limit

    result = check_rate_limit(installation_id="password-reset-ip:" + client_ip(request), limit=5, window_seconds=3600, fail_closed=True)
    if not result.allowed:
        raise HTTPException(429, "Too many requests. Try again later.",
                            headers={"Retry-After": str(result.retry_after)})
    if not password_reset_service.available():
        raise HTTPException(503, "Password recovery email is not configured")
    background.add_task(_deliver_if_registered, str(payload.email).strip().lower())
    # Unknown, inactive and rate-limited addresses receive the same public response and path.
    return {"status": "sent_if_account_exists"}


@router.post("/confirm")
def confirm_recovery(payload: RecoveryConfirm, request: Request, db: Session = Depends(get_db)) -> dict:
    from app.security.rate_limit import check_rate_limit

    result = check_rate_limit(installation_id="password-confirm-ip:" + client_ip(request), limit=10, fail_closed=True)
    if not result.allowed:
        raise HTTPException(429, "Too many requests. Try again later.",
                            headers={"Retry-After": str(result.retry_after)})
    if not password_reset_service.confirm(db, token=payload.token, new_password=payload.new_password):
        raise HTTPException(400, "Recovery link is invalid, expired or already used")
    return {"status": "password_updated"}
