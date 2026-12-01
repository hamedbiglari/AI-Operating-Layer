(()=>{"use strict";
const $=s=>document.querySelector(s), form=$("#request-form"), msg=$("#message"), email=$("#email"), code=$("#code");
const title=$("#auth-title"), subtitle=$("#auth-subtitle"), submit=$("#submit"), signupFields=$("#signup-fields"), switchCopy=$("#switch-copy"), switchLink=$("#switch-link");
const apiRoot=String(window.AIOL_SITE?.api||"").replace(/\/$/,"");
const api=apiRoot ? (apiRoot.endsWith("/api/v1")?apiRoot:apiRoot+"/api/v1") : location.origin+"/api/v1";
let mode="login", stage="request", challenge="", accessToken="";
function setMessage(text,kind="error"){msg.textContent=text;msg.dataset.kind=kind}
function setMode(){mode=location.hash.includes("signup")?"signup":"login";stage="request";challenge="";code.hidden=true;code.required=false;$("#code-label").hidden=true;signupFields.hidden=mode!=="signup";
 title.textContent=mode==="signup"?"ساخت فضای کاری":"به فضای کاری خود وارد شوید";
 subtitle.textContent=mode==="signup"?"اطلاعات را وارد کنید تا کد تأیید برای ایمیل شما ارسال شود.":"برای دریافت کد ورود، ایمیل خود را وارد کنید.";
 submit.textContent=mode==="signup"?"ارسال کد تأیید":"ارسال کد ورود";
 switchCopy.textContent=mode==="signup"?"قبلاً حساب ساخته‌اید؟":"حساب ندارید؟";
 switchLink.textContent=mode==="signup"?"ورود":"ثبت‌نام کنید";switchLink.href=mode==="signup"?"#screen-login":"#screen-signup";
 setMessage("")}
async function request(path,data,opts={}){let res;try{res=await fetch(api+path,{method:opts.method||"POST",credentials:"include",headers:{"Content-Type":"application/json",...(accessToken?{Authorization:"Bearer "+accessToken}:{})},body:data?JSON.stringify(data):undefined})}catch(e){throw Error("ارتباط با سرویس احراز هویت برقرار نشد. نشانی API و دسترسی شبکه را بررسی کنید.")}
 if(res.status===204)return null;let body=null;try{body=await res.json()}catch{}
 if(!res.ok){const detail=body?.detail;throw Error(typeof detail==="string"?detail:detail?.message||"درخواست انجام نشد. لطفاً دوباره تلاش کنید.")}
 return body}
async function checkSession(){try{const d=await request("/auth/session/refresh",null);accessToken=d.access_token;const me=await request("/auth/me",null,{method:"GET"});$("#signed-in").hidden=false;form.hidden=true;$(".auth-switch").hidden=true;title.textContent="خوش آمدید";subtitle.textContent="شما وارد حساب خود شده‌اید.";$("#user-summary").textContent=me.user?.email||"ورود موفق بود";}catch{}}
form.addEventListener("submit",async e=>{e.preventDefault();submit.disabled=true;setMessage("در حال ارتباط با سرویس…","info");
 try{if(stage==="request"){const address=email.value.trim().toLowerCase();if(!address||!email.checkValidity())throw Error("یک نشانی ایمیل معتبر وارد کنید.");
  let result;if(mode==="signup"){const owner_name=$("#owner-name").value.trim(),organization_name=$("#org-name").value.trim();if(!owner_name||organization_name.length<2)throw Error("نام و نام فضای کاری را کامل کنید.");
   result=await request("/auth/signup/request",{owner_email:address,owner_name,organization_name,website:$("#website").value.trim()||null,marketing_optin:false});
  }else result=await request("/auth/login-code/request",{email:address});
  challenge=result.challenge||"";stage="verify";code.hidden=false;$("#code-label").hidden=false;code.required=true;code.focus();submit.textContent=mode==="signup"?"تأیید کد و ساخت حساب":"تأیید کد و ورود";
  setMessage(mode==="signup"?"اگر ثبت‌نام امکان‌پذیر باشد، کد ۸ رقمی ارسال شده است.":"اگر این ایمیل حساب داشته باشد، کد ورود ارسال شده است.", "ok");
 }else{const digits=code.value.trim();if(!/^\d{8}$/.test(digits))throw Error("کد باید ۸ رقم باشد.");const address=email.value.trim().toLowerCase();
  if(mode==="signup"){await request("/auth/signup/verify",{owner_email:address,code:digits});mode="login";stage="request";location.hash="screen-login";code.value="";code.hidden=true;$("#code-label").hidden=true;code.required=false;setMode();email.value=address;setMessage("حساب ساخته شد. برای ورود، کد ورود را درخواست کنید.","ok");}
  else{const d=await request("/auth/session",{email:address,challenge,code:digits});accessToken=d.access_token;const me=await request("/auth/me",null,{method:"GET"});$("#signed-in").hidden=false;form.hidden=true;$(".auth-switch").hidden=true;title.textContent="ورود موفق";subtitle.textContent="به فضای کاری AIOL خوش آمدید.";$("#user-summary").textContent=me.user?.email||address;setMessage("","ok");}
 }}catch(err){setMessage(err.message)}finally{submit.disabled=false}});
switchLink.addEventListener("click",()=>setTimeout(setMode,0));
$("#logout").addEventListener("click",async()=>{try{await request("/auth/session",null,{method:"DELETE"})}catch{}location.reload()});
addEventListener("hashchange",setMode);setMode();checkSession();
})();