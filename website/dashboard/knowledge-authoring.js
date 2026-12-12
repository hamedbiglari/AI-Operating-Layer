(function () {
'use strict';
var screen=document.getElementById('screen-knowledge');
if(!screen||document.getElementById('knowledge-graph-workbench'))return;
var selectedKnowledge='',epoch=0,refreshCurrent=null;
function fa(){return(document.documentElement.lang||'en').slice(0,2)==='fa';}
function tr(en,faText){return fa()?faText:en;}
function live(){return window.AIOL_LIVE_STATE&&window.AIOL_LIVE_STATE();}
function api(path,method,payload){
 var s=live();if(!s)return Promise.reject(new Error(tr('Connect to Cloud Core first.','ابتدا به Cloud Core متصل شوید.')));
 var o={method:method||'GET',headers:{Authorization:'Bearer '+s.token}};
 if(payload!==undefined){o.headers['Content-Type']='application/json';o.body=JSON.stringify(payload);}
 return fetch(String(s.base).replace(/\/+$/,'')+'/api/v1'+path,o).then(function(r){
  if(r.status===204)return null;
  return r.text().then(function(b){var d=null;try{d=b?JSON.parse(b):null;}catch(_){}
   if(!r.ok){var x=d&&(d.detail||d.message);throw new Error(typeof x==='string'?x:JSON.stringify(x||('HTTP '+r.status)));}
   return d;
  });
 });
}
function el(tag,cls,text){var n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined&&text!==null)n.textContent=String(text);return n;}
function field(label,type){var w=el('label','field');w.appendChild(el('span','field__label',label));var i=el(type==='textarea'?'textarea':'input');if(type!=='textarea')i.type=type||'text';w.appendChild(i);return{wrap:w,input:i};}
function select(label,values,placeholder){var w=el('label','field');w.appendChild(el('span','field__label',label));var i=el('select');if(placeholder){var z=el('option',null,placeholder);z.value='';i.appendChild(z);} (values||[]).forEach(function(x){var o=el('option',null,x[1]);o.value=x[0];i.appendChild(o);});w.appendChild(i);return{wrap:w,input:i};}
function fill(i,items,val,label,placeholder){i.textContent='';if(placeholder){var z=el('option',null,placeholder);z.value='';i.appendChild(z);} (items||[]).forEach(function(x){var o=el('option',null,label(x));o.value=val(x);i.appendChild(o);});}
function btn(text,primary){var b=el('button',primary?'btn btn--primary':'btn btn--quiet',text);b.type='button';return b;}
function say(n,text,error){n.textContent=text||'';n.classList.toggle('is-error',!!error);n.setAttribute('role',error?'alert':'status');}
function section(title,description,open){var d=el('details','live-subpanel');d.open=!!open;d.appendChild(el('summary','card__title',title));d.appendChild(el('p','live-note',description));return d;}
function mount(){
 var current=++epoch,old=document.getElementById('knowledge-graph-workbench');if(old)old.remove();
 var root=el('section','card live-panel');root.id='knowledge-graph-workbench';
 root.appendChild(el('h2','card__title',tr('Claims, evidence, and graph relations','ادعاها، شواهد و روابط گراف')));
 root.appendChild(el('p','live-note',tr('Create and review knowledge records through tenant-scoped APIs. New claims and evidence remain unapproved until reviewed.','رکوردهای دانش را از API محدود به سازمان بسازید و بازبینی کنید. ادعاها و شواهد تازه تا زمان بازبینی تأییدشده نیستند.')));
 var top=el('div','live-toolbar'),knowledge=select(tr('Knowledge object','دانش'),[],tr('Choose a knowledge object','یک دانش انتخاب کنید')),reload=btn(tr('Refresh','به‌روزرسانی'),true);
 top.appendChild(knowledge.wrap);top.appendChild(reload);root.appendChild(top);
 var notice=el('p','live-state callout',tr('Connect to Cloud Core to load data.','برای بارگذاری داده‌ها به Cloud Core متصل شوید.'));root.appendChild(notice);

 var claimsBox=section(tr('Claims and entities','ادعاها و موجودیت‌ها'),tr('Claim lifecycle actions are explicit and leave a review trail.','عملیات بازبینی ادعا صریح است و سابقهٔ بازبینی ثبت می‌کند.'),true);
 var entityRow=el('div','live-toolbar'),entityType=field(tr('Entity type','نوع موجودیت'),'text'),entityName=field(tr('Canonical name','نام معیار'),'text'),entityAliases=field(tr('Aliases, comma separated','نام‌های مستعار، جداشده با ویرگول'),'text'),addEntity=btn(tr('Add entity','افزودن موجودیت'));
 [entityType.wrap,entityName.wrap,entityAliases.wrap,addEntity].forEach(function(n){entityRow.appendChild(n);});claimsBox.appendChild(entityRow);
 var entityMsg=el('p','live-state callout');claimsBox.appendChild(entityMsg);
 var claimRow=el('div','live-toolbar'),subject=select(tr('Subject entity','موجودیت موضوع'),[],tr('Choose subject','موضوع را انتخاب کنید')),predicate=field(tr('Predicate','گزاره'),'text');
 var objectMode=select(tr('Object representation','نوع مفعول'),[['value',tr('Text value','مقدار متنی')],['entity',tr('Entity reference','ارجاع به موجودیت')]]),objectValue=field(tr('Object value','مقدار مفعول'),'text'),objectEntity=select(tr('Object entity','موجودیت مفعول'),[],tr('Choose object entity','موجودیت مفعول را انتخاب کنید'));
 var sectionKey=field(tr('Section key (optional)','کلید بخش (اختیاری)'),'text'),confidence=field(tr('Confidence 0–1','اطمینان ۰ تا ۱'),'number');confidence.input.min='0';confidence.input.max='1';confidence.input.step='0.01';
 var addClaim=btn(tr('Create claim for review','ایجاد ادعا برای بازبینی'),true);
 [subject.wrap,predicate.wrap,objectMode.wrap,objectValue.wrap,objectEntity.wrap,sectionKey.wrap,confidence.wrap,addClaim].forEach(function(n){claimRow.appendChild(n);});claimsBox.appendChild(claimRow);
 var claimMsg=el('p','live-state callout'),claimListMsg=el('p','live-state callout'),claimList=el('div','live-body');claimsBox.appendChild(claimMsg);claimsBox.appendChild(claimListMsg);claimsBox.appendChild(claimList);root.appendChild(claimsBox);

 var evidenceBox=section(tr('Evidence records','رکوردهای شاهد'),tr('Evidence belongs to a source and is not verified support until reviewed.','شاهد به یک منبع متصل است و تا بازبینی، شاهد پشتیبانِ تأییدشده نیست.'),false);
 var evidenceRow=el('div','live-toolbar'),source=select(tr('Source','منبع'),[],tr('Choose source','منبع را انتخاب کنید')),summary=field(tr('Evidence summary','خلاصهٔ شاهد'),'textarea');
 var kind=select(tr('Evidence kind','نوع شاهد'),[['',tr('Not classified','دسته‌بندی‌نشده')],['traditional_use',tr('Traditional use','کاربرد سنتی')],['compositional',tr('Compositional','ترکیبات')],['mechanistic',tr('Mechanistic','مکانیسمی')],['animal',tr('Animal','حیوانی')],['human_clinical',tr('Human clinical','بالینی انسانی')],['other',tr('Other','سایر')]]);
 var directness=select(tr('Directness','انطباق'),[['direct',tr('Direct','مستقیم')],['indirect',tr('Indirect','غیرمستقیم')]]),strength=select(tr('Evidence strength','قدرت شاهد'),[['very_low',tr('Very low','بسیار کم')],['low',tr('Low','کم')],['moderate',tr('Moderate','متوسط')],['high',tr('High','زیاد')]]);
 var study=field(tr('Study type (optional)','نوع مطالعه (اختیاری)'),'text'),sample=field(tr('Sample size (optional)','اندازهٔ نمونه (اختیاری)'),'number');sample.input.min='0';
 var population=field(tr('Population (optional)','جامعهٔ مورد مطالعه (اختیاری)'),'text'),addEvidence=btn(tr('Create evidence for review','ایجاد شاهد برای بازبینی'),true);
 [source.wrap,summary.wrap,kind.wrap,directness.wrap,strength.wrap,study.wrap,sample.wrap,population.wrap,addEvidence].forEach(function(n){evidenceRow.appendChild(n);});evidenceBox.appendChild(evidenceRow);
 var evidenceMsg=el('p','live-state callout'),evidenceListMsg=el('p','live-state callout'),evidenceList=el('div','live-body');evidenceBox.appendChild(evidenceMsg);evidenceBox.appendChild(evidenceListMsg);evidenceBox.appendChild(evidenceList);
 var linkRow=el('div','live-toolbar'),claimChoice=select(tr('Claim','ادعا'),[],tr('Choose claim','ادعا را انتخاب کنید')),evidenceChoice=select(tr('Evidence','شاهد'),[],tr('Choose evidence','شاهد را انتخاب کنید'));
 var linkRelation=select(tr('Evidence relation','رابطهٔ شاهد'),[['supports',tr('Supports','پشتیبانی می‌کند')],['contradicts',tr('Contradicts','تناقض دارد')],['mixed',tr('Mixed','ترکیبی')],['neutral',tr('Neutral','خنثی')]]);
 var weight=field(tr('Weight 0–1 (optional)','وزن ۰ تا ۱ (اختیاری)'),'number');weight.input.min='0';weight.input.max='1';weight.input.step='0.01';
 var linkNote=field(tr('Link note (optional)','یادداشت ارتباط (اختیاری)'),'textarea'),linkButton=btn(tr('Link evidence to claim','اتصال شاهد به ادعا'));
 [claimChoice.wrap,evidenceChoice.wrap,linkRelation.wrap,weight.wrap,linkNote.wrap,linkButton].forEach(function(n){linkRow.appendChild(n);});
 evidenceBox.appendChild(el('h3','card__title',tr('Connect evidence to a claim','اتصال شاهد به ادعا')));evidenceBox.appendChild(linkRow);var linkMsg=el('p','live-state callout');evidenceBox.appendChild(linkMsg);root.appendChild(evidenceBox);

 var graphBox=section(tr('Graph relations','روابط گراف'),tr('Only registered predicates are offered. The API validates endpoint types and tenant ownership.','فقط گزاره‌های ثبت‌شده نمایش داده می‌شوند؛ API نوع گره و مالکیت سازمانی را بررسی می‌کند.'),false);
 var graphRow=el('div','live-toolbar'),graphPredicate=select(tr('Registered predicate','گزارهٔ ثبت‌شده'),[],tr('Choose predicate','گزاره را انتخاب کنید'));
 var subjectType=select(tr('Subject node type','نوع گرهٔ موضوع'),[['entity',tr('Entity','موجودیت')],['knowledge_object',tr('Knowledge object','دانش')]]);
 var subjectNode=select(tr('Subject node','گرهٔ موضوع'),[],tr('Choose node','گره را انتخاب کنید'));
 var objectType=select(tr('Object node type','نوع گرهٔ مفعول'),[['entity',tr('Entity','موجودیت')],['knowledge_object',tr('Knowledge object','دانش')]]);
 var objectNode=select(tr('Object node','گرهٔ مفعول'),[],tr('Choose node','گره را انتخاب کنید'));
 var relationConfidence=field(tr('Confidence 0–1 (optional)','اطمینان ۰ تا ۱ (اختیاری)'),'number');relationConfidence.input.min='0';relationConfidence.input.max='1';relationConfidence.input.step='0.01';
 var graphSource=select(tr('Source reference (optional)','ارجاع منبع (اختیاری)'),[],tr('No source reference','بدون ارجاع منبع')),addRelation=btn(tr('Create relation for review','ایجاد رابطه برای بازبینی'),true);
 [graphPredicate.wrap,subjectType.wrap,subjectNode.wrap,objectType.wrap,objectNode.wrap,relationConfidence.wrap,graphSource.wrap,addRelation].forEach(function(n){graphRow.appendChild(n);});graphBox.appendChild(graphRow);
 var predicateInfo=el('p','live-note'),relationMsg=el('p','live-state callout'),relationListMsg=el('p','live-state callout'),relationList=el('div','live-body');graphBox.appendChild(predicateInfo);graphBox.appendChild(relationMsg);graphBox.appendChild(relationListMsg);graphBox.appendChild(relationList);root.appendChild(graphBox);screen.appendChild(root);

 var data={knowledge:[],sources:[],entities:[],claims:[],evidence:[],relations:[],predicates:[]};
 function kLabel(x){return(x.canonical_name||x.title||tr('Knowledge object','دانش'))+' · '+x.id;}
 function entityLabel(x){return(x.canonical_name||x.id)+' · '+x.id;}
 function sourceLabel(x){return(x.title||x.url||x.id)+' · '+x.id;}
 function evidenceLabel(x){return(x.summary||x.id).slice(0,90)+' · '+x.status+' · '+x.id;}
 function claimLabel(x){return x.predicate+' → '+(x.object_value||x.object_entity_id||'')+' · '+x.status;}
 function updateNodes(type,target){var rows=type==='knowledge_object'?data.knowledge:data.entities;fill(target,rows,function(x){return x.id;},type==='knowledge_object'?kLabel:entityLabel,tr('Choose node','گره را انتخاب کنید'));}
 function render(){
  fill(knowledge.input,data.knowledge,function(x){return x.id;},kLabel,tr('Choose a knowledge object','یک دانش انتخاب کنید'));knowledge.input.value=selectedKnowledge;
  fill(subject.input,data.entities,function(x){return x.id;},entityLabel,tr('Choose subject','موضوع را انتخاب کنید'));
  fill(objectEntity.input,data.entities,function(x){return x.id;},entityLabel,tr('Choose object entity','موجودیت مفعول را انتخاب کنید'));
  fill(source.input,data.sources,function(x){return x.id;},sourceLabel,tr('Choose source','منبع را انتخاب کنید'));
  fill(graphSource.input,data.sources,function(x){return x.id;},sourceLabel,tr('No source reference','بدون ارجاع منبع'));
  fill(claimChoice.input,data.claims,function(x){return x.id;},claimLabel,tr('Choose claim','ادعا را انتخاب کنید'));
  fill(evidenceChoice.input,data.evidence,function(x){return x.id;},evidenceLabel,tr('Choose evidence','شاهد را انتخاب کنید'));
  fill(graphPredicate.input,data.predicates.filter(function(x){return x.creation_enabled;}),function(x){return x.id;},function(x){return x.label+' ('+x.id+')';},tr('Choose predicate','گزاره را انتخاب کنید'));
  updateNodes(subjectType.input.value,subjectNode.input);updateNodes(objectType.input.value,objectNode.input);
  objectValue.wrap.hidden=objectMode.input.value!=='value';objectEntity.wrap.hidden=objectMode.input.value!=='entity';
  renderClaims();renderEvidence();renderRelations();
 }
 function renderClaims(){
  claimList.textContent='';
  if(!data.claims.length)claimList.appendChild(el('p','aic-empty',tr('No claims found.','ادعایی پیدا نشد.')));
  data.claims.forEach(function(x){var c=el('article','card');c.appendChild(el('h3','card__title',x.predicate+' → '+(x.object_value||x.object_entity_id||'—')));
   c.appendChild(el('p','live-note',tr('Subject: ','موضوع: ')+x.subject_entity_id+' · '+tr('Status: ','وضعیت: ')+x.status+' · '+tr('Evidence: ','شاهد: ')+x.evidence_strength));
   if(x.status==='draft'||x.status==='pending_review')[['approved',tr('Approve','تأیید')],['rejected',tr('Reject','رد')],['disputed',tr('Dispute','مورد اختلاف')]].forEach(function(a){var b=btn(a[1]);b.addEventListener('click',function(){
    var note=window.prompt(tr('Review note (optional):','یادداشت بازبینی (اختیاری):'),'');if(note===null)return;
    api('/claims/'+encodeURIComponent(x.id)+'/review','POST',{status:a[0],note:note||null}).then(function(){return fetchKnowledgeRecords();}).catch(function(e){say(claimListMsg,tr('Review failed: ','بازبینی ناموفق بود: ')+e.message,true);});
   });c.appendChild(b);});
   claimList.appendChild(c);
  });
 }
 function renderEvidence(){
  evidenceList.textContent='';
  if(!data.evidence.length)evidenceList.appendChild(el('p','aic-empty',tr('No evidence records found.','رکورد شاهدی پیدا نشد.')));
  data.evidence.forEach(function(x){var c=el('article','card');c.appendChild(el('h3','card__title',x.summary));
   c.appendChild(el('p','live-note',tr('Source: ','منبع: ')+x.source_id+' · '+tr('Status: ','وضعیت: ')+x.status+' · '+tr('Strength: ','قدرت: ')+x.evidence_strength));
   if(x.status==='draft'||x.status==='pending_review')[['verified',tr('Verify','تأیید')],['rejected',tr('Reject','رد')]].forEach(function(a){var b=btn(a[1]);b.addEventListener('click',function(){
    var note=window.prompt(tr('Review note (optional):','یادداشت بازبینی (اختیاری):'),'');if(note===null)return;
    api('/evidence/'+encodeURIComponent(x.id)+'/review','POST',{status:a[0],note:note||null}).then(fetchEvidence).catch(function(e){say(evidenceListMsg,tr('Review failed: ','بازبینی ناموفق بود: ')+e.message,true);});
   });c.appendChild(b);});evidenceList.appendChild(c);
  });
 }
 function renderRelations(){
  relationList.textContent='';
  if(!data.relations.length)relationList.appendChild(el('p','aic-empty',tr('No graph relations found.','رابطه‌ای پیدا نشد.')));
  data.relations.forEach(function(x){
   var c=el('article','card');
   c.appendChild(el('h3','card__title',x.predicate+' · '+x.subject_type+':'+x.subject_id+' → '+x.object_type+':'+x.object_id));
   c.appendChild(el('p','live-note',tr('Validation: ','اعتبارسنجی: ')+x.validation_status+' · '+tr('State: ','وضعیت: ')+x.status));
   if(x.validation_status!=='validated'&&x.validation_status!=='rejected'&&x.validation_status!=='superseded'){
    [['validated',tr('Validate','اعتبارسنجی')],['rejected',tr('Reject','رد')]].forEach(function(action){
     var b=btn(action[1]);b.addEventListener('click',function(){
      var notes=window.prompt(tr('Review note (optional):','یادداشت بازبینی (اختیاری):'),'');if(notes===null)return;
      api('/relationships/'+encodeURIComponent(x.id)+'/reviews','POST',{to_status:action[0],notes:notes||null})
       .then(fetchRelations).catch(function(e){say(relationListMsg,tr('Review failed: ','بازبینی ناموفق بود: ')+e.message,true);});
     });c.appendChild(b);
    });
   }
   var row=el('div','live-toolbar');
   var evidencePick=select(tr('Evidence to attach','شاهد برای اتصال'),[],tr('Choose evidence','شاهد را انتخاب کنید'));
   fill(evidencePick.input,data.evidence,function(e){return e.id;},function(e){return(e.summary||e.id).slice(0,90)+' · '+e.id;},tr('Choose evidence','شاهد را انتخاب کنید'));
   var evidenceRelation=select(tr('Evidence relation','رابطهٔ شاهد'),[
    ['supports',tr('Supports','پشتیبانی می‌کند')],['contradicts',tr('Contradicts','تناقض دارد')],
    ['mixed',tr('Mixed','ترکیبی')],['neutral',tr('Neutral','خنثی')]
   ]);
   var attach=btn(tr('Attach evidence','اتصال شاهد'));
   attach.addEventListener('click',function(){
    if(!evidencePick.input.value){say(relationListMsg,tr('Choose evidence first.','ابتدا شاهد را انتخاب کنید.'),true);return;}
    attach.disabled=true;
    api('/relationships/'+encodeURIComponent(x.id)+'/evidence','POST',{evidence_id:evidencePick.input.value,relation:evidenceRelation.input.value})
     .then(function(){say(relationListMsg,tr('Evidence attached to graph relation.','شاهد به رابطهٔ گراف متصل شد.'));})
     .catch(function(e){say(relationListMsg,tr('Could not attach evidence: ','اتصال شاهد ناموفق بود: ')+e.message,true);})
     .then(function(){attach.disabled=false;});
   });
   row.appendChild(evidencePick.wrap);row.appendChild(evidenceRelation.wrap);row.appendChild(attach);
   c.appendChild(row);relationList.appendChild(c);
  });
 } function fetchKnowledgeRecords(){
  if(!selectedKnowledge){data.entities=[];data.claims=[];render();return Promise.resolve();}
  var id=encodeURIComponent(selectedKnowledge);
  return Promise.all([
   api('/knowledge/'+id+'/entities?limit=100&offset=0').then(function(p){data.entities=p.items||[];}),
   api('/claims?knowledge_object_id='+id+'&limit=100&offset=0').then(function(p){data.claims=p.items||[];})
  ]).then(render);
 }
 function fetchEvidence(){return api('/evidence?limit=100&offset=0').then(function(p){data.evidence=p.items||[];render();});}
 function fetchRelations(){return api('/relationships?limit=100&offset=0').then(function(p){data.relations=p.items||[];render();});}
 function fetchAll(){
  if(!live()){say(notice,tr('Connect to Cloud Core to load records.','برای بارگذاری رکوردها به Cloud Core متصل شوید.'),true);return;}
  say(notice,tr('Loading knowledge, sources, predicates, claims, evidence, and relations…','در حال بارگذاری دانش، منابع، گزاره‌ها، ادعاها، شواهد و روابط…'));
  Promise.allSettled([
   api('/knowledge?limit=100&offset=0').then(function(p){data.knowledge=p.items||[];}),
   api('/sources?limit=100&offset=0').then(function(p){data.sources=p.items||[];}),
   api('/relationships/predicates').then(function(p){data.predicates=p.items||[];}),
   fetchEvidence(),fetchRelations()
  ]).then(function(){
   if(current!==epoch)return;
   if(!selectedKnowledge||!data.knowledge.some(function(x){return x.id===selectedKnowledge;}))selectedKnowledge=data.knowledge.length?data.knowledge[0].id:'';
   render();
   return fetchKnowledgeRecords().then(function(){if(current===epoch)say(notice,tr('Ready. Writes and reviews are recorded by Cloud Core.','آماده است. عملیات ایجاد و بازبینی در Cloud Core ثبت می‌شوند.'));});
  }).catch(function(e){if(current===epoch)say(notice,tr('Could not load records: ','بارگذاری رکوردها ناموفق بود: ')+e.message,true);});
 }
 refreshCurrent=fetchAll;
 knowledge.input.addEventListener('change',function(){selectedKnowledge=knowledge.input.value;data.entities=[];data.claims=[];render();fetchKnowledgeRecords().catch(function(e){say(claimListMsg,e.message,true);});});
 reload.addEventListener('click',fetchAll);
 objectMode.input.addEventListener('change',function(){objectValue.wrap.hidden=objectMode.input.value!=='value';objectEntity.wrap.hidden=objectMode.input.value!=='entity';});
 subjectType.input.addEventListener('change',function(){updateNodes(subjectType.input.value,subjectNode.input);});
 objectType.input.addEventListener('change',function(){updateNodes(objectType.input.value,objectNode.input);});
 graphPredicate.input.addEventListener('change',function(){var x=data.predicates.find(function(p){return p.id===graphPredicate.input.value;});predicateInfo.textContent=x?x.description:'';});
 addEntity.addEventListener('click',function(){
  if(!selectedKnowledge||!entityType.input.value.trim()||!entityName.input.value.trim()){say(entityMsg,tr('Choose a knowledge object and enter entity type and name.','دانش، نوع و نام موجودیت را وارد کنید.'),true);return;}
  addEntity.disabled=true;
  api('/entities','POST',{knowledge_object_id:selectedKnowledge,entity_type:entityType.input.value.trim(),canonical_name:entityName.input.value.trim(),
   aliases:entityAliases.input.value.split(',').map(function(x){return x.trim();}).filter(Boolean),language:fa()?'fa':'en'})
   .then(function(){entityName.input.value='';entityAliases.input.value='';say(entityMsg,tr('Entity created.','موجودیت ساخته شد.'));return fetchKnowledgeRecords();})
   .catch(function(e){say(entityMsg,tr('Entity creation failed: ','ساخت موجودیت ناموفق بود: ')+e.message,true);})
   .then(function(){addEntity.disabled=false;});
 });
 addClaim.addEventListener('click',function(){
  if(!selectedKnowledge||!subject.input.value||!predicate.input.value.trim()){say(claimMsg,tr('Choose a subject and enter a predicate.','موضوع را انتخاب و گزاره را وارد کنید.'),true);return;}
  var body={knowledge_object_id:selectedKnowledge,subject_entity_id:subject.input.value,predicate:predicate.input.value.trim(),confidence:confidence.input.value===''?null:Number(confidence.input.value)};
  if(sectionKey.input.value.trim())body.section_key=sectionKey.input.value.trim();
  if(objectMode.input.value==='entity'){if(!objectEntity.input.value){say(claimMsg,tr('Choose an object entity.','موجودیت مفعول را انتخاب کنید.'),true);return;}body.object_entity_id=objectEntity.input.value;}
  else{if(!objectValue.input.value.trim()){say(claimMsg,tr('Enter an object value.','مقدار مفعول را وارد کنید.'),true);return;}body.object_value=objectValue.input.value.trim();}
  addClaim.disabled=true;
  api('/claims','POST',body).then(function(){predicate.input.value='';objectValue.input.value='';say(claimMsg,tr('Claim queued for review.','ادعا برای بازبینی ثبت شد.'));return fetchKnowledgeRecords();})
   .catch(function(e){say(claimMsg,tr('Claim creation failed: ','ساخت ادعا ناموفق بود: ')+e.message,true);}).then(function(){addClaim.disabled=false;});
 });
 addEvidence.addEventListener('click',function(){
  if(!source.input.value||!summary.input.value.trim()){say(evidenceMsg,tr('Choose a source and enter a summary.','منبع و خلاصه را وارد کنید.'),true);return;}
  addEvidence.disabled=true;
  api('/evidence','POST',{source_id:source.input.value,summary:summary.input.value.trim(),kind:kind.input.value||null,directness:directness.input.value,
   evidence_strength:strength.input.value,study_type:study.input.value.trim()||null,sample_size:sample.input.value===''?null:Number(sample.input.value),population:population.input.value.trim()||null})
   .then(function(){summary.input.value='';say(evidenceMsg,tr('Evidence queued for review.','شاهد برای بازبینی ثبت شد.'));return fetchEvidence();})
   .catch(function(e){say(evidenceMsg,tr('Evidence creation failed: ','ساخت شاهد ناموفق بود: ')+e.message,true);}).then(function(){addEvidence.disabled=false;});
 });
 linkButton.addEventListener('click',function(){
  if(!claimChoice.input.value||!evidenceChoice.input.value){say(linkMsg,tr('Choose a claim and evidence.','ادعا و شاهد را انتخاب کنید.'),true);return;}
  api('/claim-evidence','POST',{claim_id:claimChoice.input.value,evidence_id:evidenceChoice.input.value,relation:linkRelation.input.value,
   weight:weight.input.value===''?null:Number(weight.input.value),notes:linkNote.input.value.trim()||null})
   .then(function(){linkNote.input.value='';say(linkMsg,tr('Evidence linked. Only verified evidence affects claim strength.','شاهد متصل شد. فقط شاهد تأییدشده در قدرت ادعا اثر دارد.'));return fetchKnowledgeRecords();})
   .catch(function(e){say(linkMsg,tr('Evidence link failed: ','اتصال شاهد ناموفق بود: ')+e.message,true);});
 });
 addRelation.addEventListener('click',function(){
  if(!graphPredicate.input.value||!subjectNode.input.value||!objectNode.input.value){say(relationMsg,tr('Choose a registered predicate and both nodes.','گزارهٔ ثبت‌شده و هر دو گره را انتخاب کنید.'),true);return;}
  addRelation.disabled=true;
  api('/relationships','POST',{subject_type:subjectType.input.value,subject_id:subjectNode.input.value,predicate:graphPredicate.input.value,
   object_type:objectType.input.value,object_id:objectNode.input.value,confidence:relationConfidence.input.value===''?null:Number(relationConfidence.input.value),source_id:graphSource.input.value||null})
   .then(function(){say(relationMsg,tr('Relation queued for review.','رابطه برای بازبینی ثبت شد.'));return fetchRelations();})
   .catch(function(e){say(relationMsg,tr('Relation creation failed: ','ساخت رابطه ناموفق بود: ')+e.message,true);}).then(function(){addRelation.disabled=false;});
 });
 if(live())fetchAll();
}
mount();
document.addEventListener('aiol:live',function(){if(refreshCurrent)refreshCurrent();});
var language=document.documentElement.lang;
new MutationObserver(function(){if(document.documentElement.lang!==language){language=document.documentElement.lang;mount();}})
 .observe(document.documentElement,{attributes:true,attributeFilter:['lang']});
})();
;(function(){
  function loadSearchWorkspace(){
    if(document.getElementById('aiol-knowledge-web-search-script'))return;
    var script=document.createElement('script');script.id='aiol-knowledge-web-search-script';
    script.src='/dashboard/knowledge-web-search.js';script.defer=true;document.head.appendChild(script);
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',loadSearchWorkspace,{once:true});
  else loadSearchWorkspace();
})();
