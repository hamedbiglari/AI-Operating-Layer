(function(){
  /* Announcement bar. Bump the version in KEY when the message changes so an earlier dismissal does not silence the new one.
     The same key is read by the small script in <head>, which hides the bar before the first paint. */
  var KEY="aiol-announce:v1", root=document.documentElement;
  var bar=document.getElementById("announceBar"), btn=document.getElementById("announceClose");
  function setH(px){root.style.setProperty("--announce-h",px+"px")}
  if(!bar){setH(0);return}
  var dismissed=false;
  try{dismissed=localStorage.getItem(KEY)==="dismissed"}catch(e){}
  if(dismissed){bar.remove();root.classList.add("announce-off");setH(0);return}
  function measure(){setH(bar.offsetHeight)}
  measure();
  if(window.ResizeObserver){new ResizeObserver(measure).observe(bar)}else{addEventListener("resize",measure)}
  if(btn)btn.addEventListener("click",function(){
    bar.remove();root.classList.add("announce-off");setH(0);
    try{localStorage.setItem(KEY,"dismissed")}catch(e){}
    var b=document.querySelector(".site-header .brand"); if(b&&b.focus)b.focus({preventScroll:true});
  });
})();

/* "Get started" comet: runs along the button's real outline at a CONSTANT speed (px per second).
   A conic-gradient turns at a constant ANGLE, which looks fast on the long straight edges and slow
   at the ends of a wide pill. Here the head advances a fixed distance per second along the path. */
(function(){
  var SPEED=95;                       /* px per second, the same on every button, in every language */
  var NS="http://www.w3.org/2000/svg";
  /* a smooth tail: many thin layers that all end at the same head point, longest = faintest */
  function lerp(a,b,t){return Math.round(a+(b-a)*t)}
  function mix(c1,c2,t){return [lerp(c1[0],c2[0],t),lerp(c1[1],c2[1],t),lerp(c1[2],c2[2],t)]}
  var PINK=[244,114,182],VIOLET=[139,92,246],CYAN=[34,211,238],WHITE=[255,255,255];
  var TAIL=(function(){
    var N=24,out=[];
    for(var i=0;i<N;i++){
      var t=i/(N-1);                                  /* 0 = tail end, 1 = head */
      var len=6+122*Math.pow(1-t,1.7);
      var c=t<.45?mix(PINK,VIOLET,t/.45):t<.8?mix(VIOLET,CYAN,(t-.45)/.35):mix(CYAN,WHITE,(t-.8)/.2);
      var a=i>=N-2?.95:(.07+.10*t);
      out.push([len,"rgba("+c[0]+","+c[1]+","+c[2]+","+a.toFixed(3)+")"]);
    }
    return out;
  })();
  var reduce=window.matchMedia&&window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function mk(tag,attrs){var e=document.createElementNS(NS,tag);for(var k in attrs)e.setAttribute(k,attrs[k]);return e}
  function build(a){
    var svg=mk("svg",{"class":"nav-cta__rim","aria-hidden":"true","focusable":"false"});
    var defs=mk("defs",{}),f=mk("filter",{id:"aiolBlur"+Math.random().toString(36).slice(2,7),x:"-30%",y:"-120%",width:"160%",height:"340%"});
    f.appendChild(mk("feGaussianBlur",{stdDeviation:"4"}));defs.appendChild(f);svg.appendChild(defs);
    var glow=mk("g",{"class":"nav-cta__glow",filter:"url(#"+f.id+")"}),ring=mk("g",{});
    var segs=[];
    function add(g,len,col,w){var r=mk("rect",{stroke:col,"stroke-width":w});g.appendChild(r);segs.push({el:r,len:len})}
    TAIL.slice(12).forEach(function(t){add(glow,t[0],t[1],3)});
    TAIL.forEach(function(t){add(ring,t[0],t[1],1.5)});
    svg.appendChild(glow);svg.appendChild(ring);a.insertBefore(svg,a.firstChild);
    return {svg:svg,segs:segs,anims:[],w:0,h:0};
  }
  function layout(a,s){
    var w=a.offsetWidth,h=a.offsetHeight;
    if(!w||!h||(w===s.w&&h===s.h))return;
    s.w=w;s.h=h;
    var sw=1.5,x=sw/2,y=sw/2,rw=w-sw,rh=h-sw,rx=rh/2;
    var P=2*(rw-2*rx)+2*Math.PI*rx;     /* exact perimeter of the rounded rectangle */
    s.anims.forEach(function(an){an.cancel()});s.anims=[];
    var dur=P/SPEED*1000;
    s.segs.forEach(function(g){
      var r=g.el;
      r.setAttribute("x",x);r.setAttribute("y",y);r.setAttribute("width",rw);r.setAttribute("height",rh);
      r.setAttribute("rx",rx);r.setAttribute("ry",rx);
      var len=Math.min(g.len,P*0.45);
      r.setAttribute("stroke-dasharray",len+" "+(P-len));
      /* every layer shares the same HEAD position; only the trailing length differs */
      var from=len,to=len-P;
      if(reduce||!r.animate){r.setAttribute("stroke-dashoffset",len-P*0.6);return}
      s.anims.push(r.animate([{strokeDashoffset:from},{strokeDashoffset:to}],{duration:dur,iterations:Infinity,easing:"linear"}));
    });
  }
  function init(){
    var items=document.querySelectorAll(".nav-cta");
    Array.prototype.forEach.call(items,function(a){
      if(a.__aiolComet)return;
      var s=a.__aiolComet=build(a);
      var run=function(){layout(a,s)};
      if(window.ResizeObserver)new ResizeObserver(run).observe(a);else addEventListener("resize",run);
      run();
      if(document.fonts&&document.fonts.ready)document.fonts.ready.then(run);
      addEventListener("load",run);
    });
  }
  if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",init);else init();
})();
document.querySelectorAll(".discovery-toggle").forEach(button => {
  button.addEventListener("click", () => {
    const paused = button.closest(".discovery-slider").toggleAttribute("data-paused");
    button.setAttribute("aria-pressed", String(paused));
    button.setAttribute("aria-label", paused ? "Resume animation" : "Pause animation");
    button.textContent = paused ? "▶" : "Ⅱ";
  });
});
