/* Hover crosshair + tooltip for line charts. ES5 only, progressive enhancement:
   the page is complete without it. Labels go in via textContent (never innerHTML). */
(function () {
  if (!document.querySelectorAll || !window.JSON) { return; }
  var DAYS = ["zo", "ma", "di", "wo", "do", "vr", "za"];
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function fmtTime(ms) {
    var d = new Date(ms);
    return DAYS[d.getDay()] + " " + d.getDate() + "-" + (d.getMonth() + 1) + " " + pad(d.getHours()) + ":" + pad(d.getMinutes());
  }
  function fmtVal(v, dec) { return v.toFixed(dec).replace("-", "−").replace(".", ","); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) { e.className = cls; }
    if (text !== undefined) { e.textContent = text; }
    return e;
  }

  // Client-side staleness: compares the newest observation with the viewer's clock.
  var st = document.getElementById("stale-client");
  if (st && st.getAttribute("data-server") !== "1") {
    var last = parseInt(st.getAttribute("data-last"), 10);
    var limit = parseInt(st.getAttribute("data-limit"), 10) * 60000;
    if (!last || new Date().getTime() - last > limit) {
      st.appendChild(el("span", "icon", "\u26a0 "));
      st.appendChild(el("strong", null, "Gegevens niet actueel."));
      st.appendChild(document.createTextNode(" Laatste meting: " + (last ? fmtTime(last) : "onbekend") +
        ". De automatische verversing loopt mogelijk achter."));
      st.style.display = "block";
    }
  }

  var charts = document.querySelectorAll("svg.chart");
  for (var i = 0; i < charts.length; i++) { setup(charts[i]); }

  function setup(svg) {
    var node = document.getElementById(svg.id + "-data");
    if (!node) { return; }
    var data;
    try { data = JSON.parse(node.textContent); } catch (e) { return; }
    var hit = svg.querySelector("rect.hit");
    var xh = svg.querySelector("line.xhair");
    var fig = svg.parentNode;
    var tip = fig.querySelector(".tooltip");
    if (!hit || !xh || !tip || !data.t.length) { return; }

    function nearest(ms) {
      var lo = 0, hi = data.t.length - 1;
      while (hi - lo > 1) { var mid = (lo + hi) >> 1; if (data.t[mid] < ms) { lo = mid; } else { hi = mid; } }
      return (ms - data.t[lo] < data.t[hi] - ms) ? lo : hi;
    }
    function move(ev) {
      var r = svg.getBoundingClientRect();
      var scale = data.w / r.width;
      var vx = (ev.clientX - r.left) * scale;
      var ms = data.t0 + (vx - data.x0) / data.pw * (data.t1 - data.t0);
      var k = nearest(ms);
      var x = data.x0 + (data.t[k] - data.t0) / (data.t1 - data.t0) * data.pw;
      xh.setAttribute("x1", x); xh.setAttribute("x2", x); xh.setAttribute("visibility", "visible");
      while (tip.firstChild) { tip.removeChild(tip.firstChild); }
      tip.appendChild(el("div", "t", fmtTime(data.t[k])));
      for (var s = 0; s < data.s.length; s++) {
        var row = el("div", "row");
        var key = el("span", "k"); key.style.background = data.s[s].c;
        row.appendChild(key);
        var v = data.s[s].y[k];
        row.appendChild(el("span", "v", v === null ? "–" : fmtVal(v, data.dec) + " " + data.unit));
        row.appendChild(el("span", "n", data.s[s].n));
        tip.appendChild(row);
      }
      tip.hidden = false; tip.style.display = "block";
      var fr = fig.getBoundingClientRect();
      var left = ev.clientX - fr.left + 14;
      if (left + tip.offsetWidth > fr.width - 8) { left = ev.clientX - fr.left - tip.offsetWidth - 14; }
      tip.style.left = left + "px";
      tip.style.top = (r.top - fr.top + 8) + "px";
    }
    function leave() { xh.setAttribute("visibility", "hidden"); tip.hidden = true; tip.style.display = "none"; }
    hit.addEventListener("mousemove", move);
    hit.addEventListener("mouseleave", leave);
    hit.addEventListener("touchstart", function (e) { if (e.touches[0]) { move(e.touches[0]); } }, { passive: true });
  }
})();
