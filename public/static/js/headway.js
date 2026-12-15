// Headway: the two small behaviors the pages need. Everything else is plain HTML.
(function () {
  "use strict";

  // 1. Tooltips for chart marks. Any element with data-tip shows its text on
  //    hover or keyboard focus. The same values are printed in the tables, so
  //    nothing depends on the tooltip.
  var tip = document.getElementById("tip");
  var shown = null;

  function place(target) {
    var box = target.getBoundingClientRect();
    tip.hidden = false;
    var w = tip.offsetWidth, h = tip.offsetHeight;
    var left = Math.min(Math.max(8, box.left + box.width / 2 - w / 2), window.innerWidth - w - 8);
    var top = box.top - h - 8;
    if (top < 8) { top = box.bottom + 8; }
    tip.style.transform = "translate(" + Math.round(left) + "px," + Math.round(top) + "px)";
  }
  function show(target) {
    shown = target;
    tip.textContent = target.getAttribute("data-tip");  // textContent: the text is data, never markup
    place(target);
  }
  function hide() {
    shown = null;
    if (tip) { tip.hidden = true; }
  }
  if (tip) {
    document.addEventListener("pointerover", function (e) {
      var target = e.target.closest ? e.target.closest("[data-tip]") : null;
      if (target) { show(target); } else if (shown) { hide(); }
    });
    document.addEventListener("focusin", function (e) {
      var target = e.target.closest ? e.target.closest("[data-tip]") : null;
      if (target) { show(target); }
    });
    document.addEventListener("focusout", hide);
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") { hide(); } });
    window.addEventListener("scroll", hide, { passive: true, capture: true });
  }

  // 2. Remember whether the "SQL behind this screen" panel is open, so it
  //    stays open while clicking from screen to screen in a demo.
  var panels = document.querySelectorAll("details[data-remember]");
  Array.prototype.forEach.call(panels, function (panel) {
    var key = "headway:" + panel.getAttribute("data-remember");
    try {
      if (window.localStorage.getItem(key) === "open") { panel.open = true; }
    } catch (err) { /* storage can be blocked; the panel still works */ }
    panel.addEventListener("toggle", function () {
      try { window.localStorage.setItem(key, panel.open ? "open" : "closed"); } catch (err) { /* same */ }
    });
  });
})();
