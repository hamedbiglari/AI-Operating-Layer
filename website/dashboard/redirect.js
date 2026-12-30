const destination = new URL('../web-app/index.html', window.location.href);
destination.search = window.location.search;
destination.hash = window.location.hash;
document.getElementById('open-app').href = destination.href;
window.location.replace(destination.href);
